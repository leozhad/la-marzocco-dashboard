#!/bin/bash

set -e

echo "🚀 Deploying Serverless La Marzocco Dashboard..."

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Get script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Check if .env file exists
if [ ! -f .env ]; then
    echo -e "${RED}Error: .env file not found.${NC}"
    echo "Required variables:"
    echo "  AWS_REGION=us-west-2"
    echo "  DOMAIN_NAME=espresso.leozh.net"
    echo
    echo "La Marzocco credentials are no longer passed here. They live in the"
    echo "pipeline stack's secret, which this script looks up."
    exit 1
fi

# Read only the two settings this script accepts, rather than sourcing .env.
# Sourcing it would let the file define or overwrite any variable here, which
# includes the constants that enforce the permissions boundary - and re-pinning
# them one at a time afterwards is the kind of fix that holds until someone adds
# a third constant. Reading named keys removes the whole class instead.
read_env_value() {
    # Capture the whole value, then only strip a trailing comment, surrounding
    # whitespace, and quotes that wrap the entire value. Deliberately not
    # stopping at the first quote: that silently truncated
    # 'evil.example"; rm -rf /' to the valid-looking 'evil.example', so the
    # script would have deployed something other than what was written. Anything
    # unexpected is left intact for validation to reject.
    sed -n -E "s/^[[:space:]]*(export[[:space:]]+)?$1=(.*)$/\2/p" .env \
        | tail -n 1 \
        | sed -E 's/[[:space:]]*#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//' \
        | sed -E 's/^"(.*)"$/\1/; s/^'"'"'(.*)'"'"'$/\1/'
}

AWS_REGION="$(read_env_value AWS_REGION)"
DOMAIN_NAME="$(read_env_value DOMAIN_NAME)"

# Everything below is fixed by this script and cannot come from .env. readonly
# so that a later edit cannot reintroduce the override either.
readonly STACK_NAME="la-marzocco-dashboard"
# The pipeline stack owns the shared secret and the permissions boundary that
# every application role carries. A manual deploy must pass the same values the
# pipeline does, so take them from its exports instead of guessing.
readonly PIPELINE_STACK="la-marzocco-deployment-pipeline"
readonly EXPECTED_BOUNDARY_SUFFIX=":policy/la-marzocco-deployment-pipeline-app-role-boundary"
readonly EXPECTED_DEVICE_BOUNDARY_SUFFIX=":policy/la-marzocco-deployment-pipeline-device-role-boundary"

# Check required variables
required_vars=("AWS_REGION" "DOMAIN_NAME")
for var in "${required_vars[@]}"; do
    if [ -z "${!var}" ]; then
        echo -e "${RED}Error: $var is not set in .env file${NC}"
        exit 1
    fi
done

# Validate before use: the region selects which account's stack the boundary is
# read from, and the domain ends up in a CloudFormation parameter.
if ! printf '%s' "$AWS_REGION" | grep -qE '^[a-z]{2}(-[a-z]+)+-[0-9]$'; then
    echo -e "${RED}Error: AWS_REGION is not a valid region name: $AWS_REGION${NC}"
    exit 1
fi
if ! printf '%s' "$DOMAIN_NAME" | grep -qE '^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$'; then
    echo -e "${RED}Error: DOMAIN_NAME is not a valid domain name: $DOMAIN_NAME${NC}"
    exit 1
fi

echo -e "${BLUE}Configuration:${NC}"
echo "  AWS Region: $AWS_REGION"
echo "  Domain: $DOMAIN_NAME"
echo "  Pipeline stack: $PIPELINE_STACK"
echo "  Stack Name: $STACK_NAME"
echo ""

echo -e "${YELLOW}Step 1: Preparing Lambda deployment package...${NC}"

# Create temporary directory for Lambda package
TEMP_DIR=$(mktemp -d)
chmod 700 "$TEMP_DIR"
echo "Using temporary directory: $TEMP_DIR"

# The generated parameters file and the invoke response go in their own
# directory outside the repository, and the trap removes both directories
# however the script exits. Both files used to be written into the working tree
# and deleted only on the success path, so under set -e any CloudFormation or
# Lambda failure left them behind.
#
# Deliberately a second directory rather than a corner of TEMP_DIR: TEMP_DIR is
# zipped whole into the Lambda deployment package, so anything placed there is
# shipped to the function. The zip currently runs before the parameters file is
# written, which is the only reason that was not already happening, and that is
# too subtle a thing to leave as the safeguard.
WORK_DIR=$(mktemp -d)
chmod 700 "$WORK_DIR"
PARAMS_FILE="$WORK_DIR/parameters.json"
RESPONSE_FILE="$WORK_DIR/response.json"
cleanup() {
    rm -rf "$TEMP_DIR" "$WORK_DIR"
}
trap cleanup EXIT

# Copy Lambda function
cp src/lambda_function.py "$TEMP_DIR/"
cp -R web "$TEMP_DIR/web"

# Install Python dependencies
echo "Installing Python dependencies..."
pip3 install -r requirements.txt -t "$TEMP_DIR/" --quiet

# Create deployment package
cd "$TEMP_DIR"
zip -r lambda_function.zip . > /dev/null
LAMBDA_ZIP_PATH="$TEMP_DIR/lambda_function.zip"

# Go back to script directory
cd "$SCRIPT_DIR"

echo -e "${GREEN}✅ Lambda package created${NC}"

echo -e "${YELLOW}Step 2: Updating parameters file...${NC}"

# Create parameters file with actual values
lookup_export() {
    aws cloudformation describe-stacks \
        --stack-name "$PIPELINE_STACK" \
        --region "$AWS_REGION" \
        --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" \
        --output text 2>/dev/null
}

SECRET_ARN="$(lookup_export LaMarzoccoSecretName)"
BOUNDARY_ARN="$(lookup_export AppRoleBoundaryArn)"
DEVICE_BOUNDARY_ARN="$(lookup_export DeviceRoleBoundaryArn)"

# Refuse to deploy rather than deploy roles with no permissions boundary. The
# boundary is the only cap on what the deploy role can grant those roles, so a
# deploy that silently omitted it would hand out six unconstrained roles.
for pair in "LaMarzoccoSecretName:$SECRET_ARN" "AppRoleBoundaryArn:$BOUNDARY_ARN" \
            "DeviceRoleBoundaryArn:$DEVICE_BOUNDARY_ARN"; do
    if [ -z "${pair#*:}" ] || [ "${pair#*:}" = "None" ]; then
        echo -e "${RED}Error: ${pair%%:*} is not exported by stack $PIPELINE_STACK.${NC}"
        echo "Deploy cloudformation/pipeline.yaml first; it owns both values."
        exit 1
    fi
done

# Confirm the boundary is the one this pipeline owns and not some other policy
# that happens to be exported under that name. main.yaml pins this too; failing
# here gives a readable error instead of a CloudFormation parameter rejection.
case "$BOUNDARY_ARN" in
    *"$EXPECTED_BOUNDARY_SUFFIX") ;;
    *)
        echo -e "${RED}Error: unexpected permissions boundary: $BOUNDARY_ARN${NC}"
        echo "Expected an ARN ending in $EXPECTED_BOUNDARY_SUFFIX"
        exit 1
        ;;
esac
echo "  Permissions boundary: $BOUNDARY_ARN"

# The device boundary is a different policy, not a second name for the same one.
# Supplying the app boundary for the device role caps the device at nothing,
# because that boundary denies anything without lambda:SourceFunctionArn; going
# the other way strips a Lambda role's KMS exemption and stops the function
# starting. Both failures are confusing after the fact, so check here.
case "$DEVICE_BOUNDARY_ARN" in
    *"$EXPECTED_DEVICE_BOUNDARY_SUFFIX") ;;
    *)
        echo -e "${RED}Error: unexpected device permissions boundary: $DEVICE_BOUNDARY_ARN${NC}"
        echo "Expected an ARN ending in $EXPECTED_DEVICE_BOUNDARY_SUFFIX"
        exit 1
        ;;
esac
if [ "$DEVICE_BOUNDARY_ARN" = "$BOUNDARY_ARN" ]; then
    echo -e "${RED}Error: both boundaries resolved to the same policy.${NC}"
    echo "The device role needs its own; see DeviceRoleBoundary in pipeline.yaml."
    exit 1
fi
echo "  Device boundary:      $DEVICE_BOUNDARY_ARN"

# Written to the temporary directory, not over the tracked
# cloudformation/parameters.json as it used to be. Both ARNs below contain the
# 12-digit account id - Ref on an AWS::SecretsManager::Secret returns the full
# secret ARN, and the boundary is an IAM policy ARN - so every run of this
# script committed the account id into a tracked file. That is the identifier
# the sweep script was just rewritten to discover at run time rather than carry
# as a literal, on the grounds that it appears nowhere else in the repository
# and that the repository may be open sourced; writing it here put it straight
# back. The tracked file keeps the three account-independent parameters it has
# today and is no longer rewritten by a deploy.
cat > "$PARAMS_FILE" << EOF
[
  {
    "ParameterKey": "ProjectName",
    "ParameterValue": "la-marzocco-dashboard"
  },
  {
    "ParameterKey": "DomainName",
    "ParameterValue": "$DOMAIN_NAME"
  },
  {
    "ParameterKey": "Environment",
    "ParameterValue": "production"
  },
  {
    "ParameterKey": "LaMarzoccoSecretName",
    "ParameterValue": "$SECRET_ARN"
  },
  {
    "ParameterKey": "AppRoleBoundaryArn",
    "ParameterValue": "$BOUNDARY_ARN"
  },
  {
    "ParameterKey": "DeviceRoleBoundaryArn",
    "ParameterValue": "$DEVICE_BOUNDARY_ARN"
  }
]
EOF
chmod 600 "$PARAMS_FILE"

echo -e "${GREEN}✅ Parameters file written to $PARAMS_FILE${NC}"

echo -e "${YELLOW}Step 3: Deploying AWS infrastructure...${NC}"

# Check if stack exists
if aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$AWS_REGION" > /dev/null 2>&1; then
    echo "Stack exists, updating..."
    OPERATION="update-stack"
    WAIT_CONDITION="stack-update-complete"
else
    echo "Stack does not exist, creating..."
    OPERATION="create-stack"
    WAIT_CONDITION="stack-create-complete"
fi

# Deploy the stack
aws cloudformation $OPERATION \
    --stack-name "$STACK_NAME" \
    --template-body file://cloudformation/main.yaml \
    --parameters file://"$PARAMS_FILE" \
    --capabilities CAPABILITY_NAMED_IAM \
    \
    --region "$AWS_REGION"

if [ $? -eq 0 ]; then
    echo -e "${GREEN}✅ CloudFormation stack deployment initiated${NC}"
    
    echo "Waiting for stack deployment to complete..."
    aws cloudformation wait $WAIT_CONDITION \
        --stack-name "$STACK_NAME" \
        \
        --region "$AWS_REGION"
    
    if [ $? -eq 0 ]; then
        echo -e "${GREEN}✅ Infrastructure deployed successfully${NC}"
    else
        echo -e "${RED}❌ Infrastructure deployment failed${NC}"
        echo "Check the CloudFormation console for details"
        exit 1
    fi
else
    echo -e "${RED}❌ Failed to initiate infrastructure deployment${NC}"
    exit 1
fi

echo -e "${YELLOW}Step 4: Updating Lambda function code...${NC}"

# Get Lambda function name from stack outputs
LAMBDA_FUNCTION_NAME=$(aws cloudformation describe-stacks \
    --stack-name "$STACK_NAME" \
    \
    --region "$AWS_REGION" \
    --query 'Stacks[0].Outputs[?OutputKey==`LambdaFunctionName`].OutputValue' \
    --output text)

if [ -n "$LAMBDA_FUNCTION_NAME" ]; then
    echo "Updating Lambda function: $LAMBDA_FUNCTION_NAME"
    
    # Update Lambda function code
    aws lambda update-function-code \
        --function-name "$LAMBDA_FUNCTION_NAME" \
        --zip-file fileb://"$LAMBDA_ZIP_PATH" \
        \
        --region "$AWS_REGION" > /dev/null
    
    if [ $? -eq 0 ]; then
        echo -e "${GREEN}✅ Lambda function code updated${NC}"
    else
        echo -e "${RED}❌ Failed to update Lambda function code${NC}"
    fi
else
    echo -e "${RED}❌ Could not retrieve Lambda function name from stack outputs${NC}"
fi


echo -e "${YELLOW}Step 5: Getting stack outputs...${NC}"

# Get all stack outputs
OUTPUTS=$(aws cloudformation describe-stacks \
    --stack-name "$STACK_NAME" \
    \
    --region "$AWS_REGION" \
    --query 'Stacks[0].Outputs')

# Parse individual outputs
DASHBOARD_URL=$(echo "$OUTPUTS" | jq -r '.[] | select(.OutputKey=="DashboardURL") | .OutputValue')
S3_BUCKET_NAME=$(echo "$OUTPUTS" | jq -r '.[] | select(.OutputKey=="S3BucketName") | .OutputValue')
CLOUDFRONT_DISTRIBUTION_ID=$(echo "$OUTPUTS" | jq -r '.[] | select(.OutputKey=="CloudFrontDistributionId") | .OutputValue')

echo ""
echo -e "${GREEN}🎉 Deployment completed successfully!${NC}"
echo ""
echo -e "${BLUE}Resources created:${NC}"
echo "  Lambda Function: $LAMBDA_FUNCTION_NAME"
echo "  S3 Bucket: $S3_BUCKET_NAME"
echo "  CloudFront Distribution: $CLOUDFRONT_DISTRIBUTION_ID"
echo "  Dashboard URL: $DASHBOARD_URL"
echo ""

echo -e "${YELLOW}Step 6: Testing the Lambda function...${NC}"

# Trigger the Lambda function manually for initial test
echo "Triggering initial dashboard update..."
aws lambda invoke \
    \
    --region "$AWS_REGION" \
    --function-name "$LAMBDA_FUNCTION_NAME" \
    --payload '{}' \
    "$RESPONSE_FILE"

if [ $? -eq 0 ]; then
    echo -e "${GREEN}✅ Lambda function executed successfully${NC}"
    echo "Response:"
    jq . < "$RESPONSE_FILE"
else
    echo -e "${RED}❌ Lambda function execution failed${NC}"
    echo "Check CloudWatch logs for details:"
    echo "  aws logs tail /aws/lambda/$LAMBDA_FUNCTION_NAME --region $AWS_REGION --follow"
fi

echo ""
echo -e "${GREEN}🎉 Serverless deployment completed!${NC}"
echo ""
echo -e "${BLUE}Next steps:${NC}"
echo "1. Wait a few minutes for DNS and SSL certificate to propagate"
echo "2. Visit your dashboard: $DASHBOARD_URL"
echo "3. The dashboard will update automatically every 5 minutes"
echo ""
echo -e "${BLUE}Monitoring:${NC}"
echo "• CloudWatch Logs: aws logs tail /aws/lambda/$LAMBDA_FUNCTION_NAME --region $AWS_REGION --follow"
echo "• Lambda Metrics: AWS Console → Lambda → $LAMBDA_FUNCTION_NAME"
echo "• S3 Bucket: AWS Console → S3 → $S3_BUCKET_NAME"
echo "• CloudFormation: AWS Console → CloudFormation → $STACK_NAME"
echo ""
echo -e "${BLUE}Management:${NC}"
echo "• Update stack: ./deploy-cloudformation.sh"
echo "• Delete stack: aws cloudformation delete-stack --stack-name $STACK_NAME --region $AWS_REGION"
echo ""
echo -e "${YELLOW}Note: The EventBridge rule will trigger the function every 5 minutes automatically.${NC}"
