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
echo -e "${YELLOW}Step 1: Checking if pipeline stack exists...${NC}"

# Check if stack exists
if aws cloudformation describe-stacks --stack-name "$STACK_NAME" --profile "$PROFILE" --region "$REGION" >/dev/null 2>&1; then
    echo "Stack exists, updating..."
    aws cloudformation update-stack \
        --stack-name "$STACK_NAME" \
        --template-body file://cloudformation/pipeline.yaml \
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
        --template-body file://cloudformation/pipeline.yaml \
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
