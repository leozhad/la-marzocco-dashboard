#!/bin/bash

set -e

echo "🗑️  Cleaning up La Marzocco Dashboard..."

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Get script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Stack name. readonly: this script deletes whatever this names, so it must not
# be reachable from outside the script, and a later edit must not make it so.
readonly STACK_NAME="la-marzocco-dashboard"

# Read only the one setting this script accepts, rather than sourcing .env.
# source runs the file as shell code, which both executes anything in it and
# lets it define or overwrite any variable here - including S3_BUCKET_NAME,
# which feeds a recursive delete. Reading named keys removes the whole class.
# Same helper as deploy.sh, kept identical on purpose.
read_env_value() {
    # Capture the whole value, then only strip a trailing comment, surrounding
    # whitespace, and quotes that wrap the entire value. Deliberately not
    # stopping at the first quote: that silently truncated
    # 'evil.example"; rm -rf /' to the valid-looking 'evil.example', so the
    # script would have acted on something other than what was written.
    sed -n -E "s/^[[:space:]]*(export[[:space:]]+)?$1=(.*)$/\2/p" .env \
        | tail -n 1 \
        | sed -E 's/[[:space:]]*#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//' \
        | sed -E 's/^"(.*)"$/\1/; s/^'"'"'(.*)'"'"'$/\1/'
}

if [ -f .env ]; then
    AWS_REGION="$(read_env_value AWS_REGION)"
fi
AWS_REGION="${AWS_REGION:-us-west-2}"

# Validate before use: the region selects which account's stack is deleted.
if ! printf '%s' "$AWS_REGION" | grep -qE '^[a-z]{2}(-[a-z]+)+-[0-9]$'; then
    echo -e "${RED}Error: AWS_REGION is not a valid region name: $AWS_REGION${NC}"
    exit 1
fi
readonly AWS_REGION

echo -e "${BLUE}Configuration:${NC}"
echo "  AWS Region: $AWS_REGION"
echo "  Stack Name: $STACK_NAME"
echo ""

# Check if stack exists
if ! aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$AWS_REGION" > /dev/null 2>&1; then
    echo -e "${YELLOW}Stack '$STACK_NAME' does not exist or is already deleted.${NC}"
    exit 0
fi

# Start all three empty, so that the only way they can hold a value below is
# for this script to have read it out of the stack's own outputs. They were
# previously left unset when the stack reported no outputs, and S3_BUCKET_NAME
# then reached the recursive delete holding whatever happened to be in scope.
DASHBOARD_URL=""
S3_BUCKET_NAME=""
LAMBDA_FUNCTION_NAME=""

# Get stack outputs before deletion
echo -e "${BLUE}Current stack resources:${NC}"
OUTPUTS=$(aws cloudformation describe-stacks \
    --stack-name "$STACK_NAME" \
    \
    --region "$AWS_REGION" \
    --query 'Stacks[0].Outputs' 2>/dev/null || echo "[]")

if [ "$OUTPUTS" != "[]" ] && [ "$OUTPUTS" != "null" ]; then
    DASHBOARD_URL=$(echo "$OUTPUTS" | jq -r '.[] | select(.OutputKey=="DashboardURL") | .OutputValue' 2>/dev/null || echo "N/A")
    S3_BUCKET_NAME=$(echo "$OUTPUTS" | jq -r '.[] | select(.OutputKey=="S3BucketName") | .OutputValue' 2>/dev/null || echo "N/A")
    LAMBDA_FUNCTION_NAME=$(echo "$OUTPUTS" | jq -r '.[] | select(.OutputKey=="LambdaFunctionName") | .OutputValue' 2>/dev/null || echo "N/A")
    
    echo "  Dashboard URL: $DASHBOARD_URL"
    echo "  S3 Bucket: $S3_BUCKET_NAME"
    echo "  Lambda Function: $LAMBDA_FUNCTION_NAME"
else
    echo "  No outputs available or stack in transition state"
fi

echo ""
echo -e "${YELLOW}⚠️  WARNING: This will permanently delete all resources created by the stack!${NC}"
echo "This includes:"
echo "  • Lambda function and logs"
echo "  • S3 bucket and all contents"
echo "  • CloudFront distribution"
echo "  • SSL certificate"
echo "  • Route53 DNS records"
echo "  • Secrets Manager secret"
echo "  • All associated IAM roles and policies"
echo ""

read -p "Are you sure you want to delete the stack? (type 'yes' to confirm): " -r
if [[ ! $REPLY == "yes" ]]; then
    echo "Deletion cancelled."
    exit 0
fi

echo ""
echo -e "${YELLOW}Step 1: Emptying S3 bucket (if it exists)...${NC}"

# Try to empty S3 bucket first (CloudFormation can't delete non-empty buckets)
if [ "$S3_BUCKET_NAME" != "N/A" ] && [ -n "$S3_BUCKET_NAME" ]; then
    echo "Emptying S3 bucket: $S3_BUCKET_NAME"
    aws s3 rm s3://"$S3_BUCKET_NAME" --recursive --region "$AWS_REGION" 2>/dev/null || echo "Bucket already empty or doesn't exist"
    echo -e "${GREEN}✅ S3 bucket emptied${NC}"
else
    echo "No S3 bucket to empty"
fi

echo -e "${YELLOW}Step 2: Deleting AWS infrastructure...${NC}"

# Delete the stack
aws cloudformation delete-stack \
    --stack-name "$STACK_NAME" \
    \
    --region "$AWS_REGION"

if [ $? -eq 0 ]; then
    echo -e "${GREEN}✅ Stack deletion initiated${NC}"
    
    echo "Waiting for stack deletion to complete..."
    echo "This may take several minutes..."
    
    aws cloudformation wait stack-delete-complete \
        --stack-name "$STACK_NAME" \
        \
        --region "$AWS_REGION"
    
    if [ $? -eq 0 ]; then
        echo -e "${GREEN}✅ Stack deleted successfully${NC}"
    else
        echo -e "${RED}❌ Stack deletion failed or timed out${NC}"
        echo "Check the CloudFormation console for details:"
        echo "  https://console.aws.amazon.com/cloudformation/home?region=$AWS_REGION"
        exit 1
    fi
else
    echo -e "${RED}❌ Failed to initiate stack deletion${NC}"
    exit 1
fi

echo ""
echo -e "${GREEN}🎉 Cleanup completed successfully!${NC}"
echo ""
echo -e "${BLUE}What was deleted:${NC}"
echo "  • CloudFormation stack: $STACK_NAME"
echo "  • All AWS resources created by the stack"
echo "  • Lambda function and CloudWatch logs"
echo "  • S3 bucket and all contents"
echo "  • CloudFront distribution"
echo "  • SSL certificate"
echo "  • Route53 DNS records"
echo "  • Secrets Manager secret with La Marzocco credentials"
echo "  • IAM roles and policies"
echo ""
echo -e "${YELLOW}Note: Your domain's hosted zone was preserved if it existed before stack creation.${NC}"
echo ""
echo -e "${BLUE}To redeploy:${NC}"
echo "  ./deploy-cloudformation.sh"
