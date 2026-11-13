#!/bin/bash

# Deploy CodePipeline for La Marzocco Dashboard
# This script sets up the CI/CD pipeline that will automatically deploy changes from GitHub

set -e

# Configuration. readonly because these two name the stack this script updates
# and the account it reaches: an assignment that could reach them from outside
# would redirect the deploy, and a later edit cannot reintroduce one by accident.
readonly STACK_NAME="la-marzocco-deployment-pipeline"
readonly REGION="us-west-2"
# Deliberately not readonly: honouring the caller's profile is the point.
PROFILE="${AWS_PROFILE:-default}"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo -e "${BLUE}🚀 Deploying CodePipeline for La Marzocco Dashboard...${NC}"

# Check if required files exist
if [ ! -f "cloudformation/pipeline.yaml" ]; then
    echo -e "${RED}❌ Error: cloudformation/pipeline.yaml not found${NC}"
    exit 1
fi

if [ ! -f "cloudformation/pipeline-parameters.json" ]; then
    echo -e "${RED}❌ Error: cloudformation/pipeline-parameters.json not found${NC}"
    exit 1
fi

# .env is no longer read here at all. It used to be loaded with
# 'export $(cat .env | grep -v '^#' | xargs)', which is unquoted command
# substitution: the file's contents were word-split and glob-expanded by the
# shell, so a line in .env could define STACK_NAME or REGION and silently
# redirect this deploy to another stack or region, and a '*' in any value would
# have expanded against the working directory.
#
# Nothing in .env is needed. The only value this script ever read from it was
# DOMAIN_NAME, and only to print it - the domain CloudFormation actually
# receives comes from the parameters file. Read it from there instead, so what
# is displayed is what will be deployed.
if command -v jq >/dev/null 2>&1; then
    DOMAIN_NAME="$(jq -r '.[] | select(.ParameterKey=="DomainName") | .ParameterValue' \
        cloudformation/pipeline-parameters.json)"
else
    DOMAIN_NAME="(jq not installed; see cloudformation/pipeline-parameters.json)"
fi

echo -e "${BLUE}Configuration:${NC}"
echo "  AWS Region: $REGION"
echo "  Stack Name: $STACK_NAME"
echo "  Domain: $DOMAIN_NAME"
echo "  GitHub Repo: leozhad/la-marzocco-dashboard"

# No parameters file is generated. This script used to pipe
# pipeline-parameters.json through three seds that substituted a GitHub PAT and
# the La Marzocco username and password into it. Every one of those values sat
# in the sed process's argv, where any local user could read it out of ps, and
# any '/', '&' or newline in a token would have corrupted the substitution into
# a parameters file that deployed something other than what was written.
#
# None of it was still doing anything: the template takes no token or credential
# parameter, the stack authenticates to GitHub through the CodeStar connection it
# creates, the La Marzocco credentials live in the secret the stack owns, and the
# REPLACE_WITH_* placeholders the seds looked for appear nowhere outside those
# sed patterns. So the whole pipeline is gone rather than hardened, which also
# removes the temporary file it needed and any question of cleaning it up.
readonly TEMPLATE_FILE="cloudformation/pipeline.yaml"
# CloudFormation's own two limits on the same template. An inline --template-body
# may be 51,200 bytes; one fetched from S3 may be 1,048,576. This template passed
# the first some time ago and nobody noticed, because the error names the request
# rather than the file: every run of this script has been failing with
# "ValidationError: template body is too long" and deploying nothing.
readonly MAX_INLINE_BYTES=51200
readonly MAX_S3_BYTES=1048576

template_bytes=$(wc -c < "$TEMPLATE_FILE" | tr -d ' ')
if [ "$template_bytes" -gt "$MAX_S3_BYTES" ]; then
    echo -e "${RED}Error: $TEMPLATE_FILE is $template_bytes bytes, over the" \
            "$MAX_S3_BYTES byte limit for an S3-hosted template.${NC}"
    echo "Split it into nested stacks; there is no larger option."
    exit 1
fi

# The template goes through S3 rather than inline, so size stops being a cliff
# this script walks off. Uploaded under a content hash: two operators deploying
# different working trees cannot overwrite each other mid-deploy, re-running with
# no change re-uses the same object, and the key in CloudFormation's event log
# identifies exactly which bytes were deployed.
template_hash=$(shasum -a 256 "$TEMPLATE_FILE" | cut -c1-16)
readonly TEMPLATE_KEY="pipeline-templates/pipeline-${template_hash}.yaml"

stack_exists=false
if aws cloudformation describe-stacks --stack-name "$STACK_NAME" \
        --profile "$PROFILE" --region "$REGION" >/dev/null 2>&1; then
    stack_exists=true
fi

# The bucket the stack already owns: versioned, encrypted, and public-access
# blocked by the template that created it. Deliberately not created here - a
# bucket made by a shell script would be infrastructure outside CloudFormation,
# and an unversioned, unencrypted one at that. On a clean account the stack does
# not exist yet, so there is nothing to read it from; that case is an explicit
# TEMPLATE_BUCKET rather than a bucket invented at deploy time.
TEMPLATE_BUCKET="${TEMPLATE_BUCKET:-}"
if [ -z "$TEMPLATE_BUCKET" ]; then
    if [ "$stack_exists" = true ]; then
        TEMPLATE_BUCKET="$(aws cloudformation describe-stacks \
            --stack-name "$STACK_NAME" --profile "$PROFILE" --region "$REGION" \
            --query "Stacks[0].Outputs[?OutputKey=='ArtifactsBucket'].OutputValue" \
            --output text 2>/dev/null)"
    fi
fi
if [ -z "$TEMPLATE_BUCKET" ] || [ "$TEMPLATE_BUCKET" = "None" ]; then
    echo -e "${RED}Error: no bucket to stage the template in.${NC}"
    echo "The template is $template_bytes bytes, over the $MAX_INLINE_BYTES byte"
    echo "inline limit, so it has to be fetched from S3."
    echo
    echo "This stack does not exist yet, so its artifacts bucket does not either."
    echo "Set TEMPLATE_BUCKET to a bucket in $REGION you already own:"
    echo "  TEMPLATE_BUCKET=my-bucket ./deploy-pipeline.sh"
    exit 1
fi
readonly TEMPLATE_BUCKET

echo -e "${YELLOW}Step 1: Staging the template in S3...${NC}"
echo "  $template_bytes bytes -> s3://$TEMPLATE_BUCKET/$TEMPLATE_KEY"
if ! aws s3api put-object \
        --bucket "$TEMPLATE_BUCKET" \
        --key "$TEMPLATE_KEY" \
        --body "$TEMPLATE_FILE" \
        --server-side-encryption AES256 \
        --profile "$PROFILE" \
        --region "$REGION" >/dev/null; then
    echo -e "${RED}Error: could not upload the template to s3://$TEMPLATE_BUCKET${NC}"
    exit 1
fi

template_url="https://${TEMPLATE_BUCKET}.s3.${REGION}.amazonaws.com/${TEMPLATE_KEY}"

# Validate what was uploaded, not what is on disk, so a truncated or mangled
# upload is caught before it becomes a stack operation.
if ! aws cloudformation validate-template --template-url "$template_url" \
        --profile "$PROFILE" --region "$REGION" >/dev/null; then
    echo -e "${RED}Error: the uploaded template failed validation.${NC}"
    exit 1
fi
echo -e "${GREEN}✅ Template staged and validated${NC}"

echo -e "${YELLOW}Step 2: Deploying the pipeline stack...${NC}"
if [ "$stack_exists" = true ]; then
    echo "Stack exists, updating..."
    aws cloudformation update-stack \
        --stack-name "$STACK_NAME" \
        --template-url "$template_url" \
        --parameters file://cloudformation/pipeline-parameters.json \
        --capabilities CAPABILITY_NAMED_IAM \
        --profile "$PROFILE" \
        --region "$REGION"

    echo -e "${YELLOW}Waiting for stack update to complete...${NC}"
    aws cloudformation wait stack-update-complete \
        --stack-name "$STACK_NAME" \
        --profile "$PROFILE" \
        --region "$REGION"
else
    echo "Stack does not exist, creating..."
    aws cloudformation create-stack \
        --stack-name "$STACK_NAME" \
        --template-url "$template_url" \
        --parameters file://cloudformation/pipeline-parameters.json \
        --capabilities CAPABILITY_NAMED_IAM \
        --profile "$PROFILE" \
        --region "$REGION"

    echo -e "${YELLOW}Waiting for stack creation to complete...${NC}"
    aws cloudformation wait stack-create-complete \
        --stack-name "$STACK_NAME" \
        --profile "$PROFILE" \
        --region "$REGION"
fi

echo -e "${GREEN}✅ Pipeline deployment completed successfully!${NC}"

# Get pipeline information
PIPELINE_NAME=$(aws cloudformation describe-stacks \
    --stack-name "$STACK_NAME" \
    --profile "$PROFILE" \
    --region "$REGION" \
    --query 'Stacks[0].Outputs[?OutputKey==`PipelineName`].OutputValue' \
    --output text)

PIPELINE_URL=$(aws cloudformation describe-stacks \
    --stack-name "$STACK_NAME" \
    --profile "$PROFILE" \
    --region "$REGION" \
    --query 'Stacks[0].Outputs[?OutputKey==`PipelineUrl`].OutputValue' \
    --output text)

echo -e "${GREEN}🎉 CodePipeline Setup Complete!${NC}"
echo ""
echo -e "${BLUE}Pipeline Details:${NC}"
echo "  Pipeline Name: $PIPELINE_NAME"
echo "  Pipeline URL: $PIPELINE_URL"
echo ""
echo -e "${YELLOW}📋 What happens next:${NC}"
echo "  1. The pipeline will automatically trigger when you push to GitHub"
echo "  2. It will build your Lambda deployment package"
echo "  3. Deploy infrastructure changes via CloudFormation"
echo "  4. Update your Lambda function with new code"
echo ""
echo -e "${GREEN}🚀 To trigger a deployment, simply push changes to your GitHub repository!${NC}"
echo ""
echo -e "${BLUE}Monitor your pipeline at:${NC}"
echo "$PIPELINE_URL"
