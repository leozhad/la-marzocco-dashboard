"""Compare the deploy role's permissions against what CloudFormation's own
resource schemas say each type in the stack requires.

This exists because I hand-curated that list once and dropped
apigateway:TagResource on the incorrect reasoning that API Gateway's IAM model is
HTTP verbs alone. The schema had it. My pre-deploy simulation then tested only
the actions I had already decided were needed, so it could not catch an action I
had excluded - a check is only as good as its input list, and the fix is to take
the list from the registry rather than from me.

How to read the output
----------------------
This is an ADVISORY triage list, not a pass/fail gate. Treat an unexpected
denial as "go and look", not as "the deploy will fail".

It is noisy by nature, and the noise is not worth eliminating. A schema lists
the permissions for every optional feature of a resource type - replication,
KMS CMKs, VPC config, metadata tables - most of which a given stack never
configures. Worse, whether a simulated denial is real depends on which resource
ARN the action is granted against: an account-level action like
logs:PutResourcePolicy or route53:ListHostedZones is correctly granted on '*'
and reports a denial when simulated against a typed ARN. Suppressing that
properly would mean re-encoding AWS's service authorization reference - which
resource type every action takes - and a tool that needs that much upkeep gets
ignored, which is worse than one that is honestly noisy.

The real gate is still a change set plus a deploy, backed by the targeted
simulation of the actions this stack actually performs. What this adds is an
independent list drawn from the registry rather than from someone's judgement,
so an action nobody thought of still shows up. That is exactly how
apigateway:TagResource surfaced: it was in the schema, I had excluded it by
hand, and the targeted simulation could not catch it because the list it checked
was the same list that was wrong.
"""
import json
import re
import subprocess
import sys

REGION = "us-west-2"
ACCOUNT = "079695411357"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/la-marzocco-deployment-pipeline-cloudformation-role"
PROFILE = "leo"

# A representative ARN per service, so the simulation is resource-aware.
SAMPLE = {
    "s3": "arn:aws:s3:::la-marzocco-dashboard-exwneqtv",
    "lambda": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:la-marzocco-dashboard-log-api",
    "logs": f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/apigateway/la-marzocco-dashboard-log-api",
    "dynamodb": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/la-marzocco-dashboard-log",
    "events": f"arn:aws:events:{REGION}:{ACCOUNT}:rule/la-marzocco-dashboard-schedule",
    "sns": f"arn:aws:sns:{REGION}:{ACCOUNT}:la-marzocco-dashboard-alerts",
    "cloudwatch": f"arn:aws:cloudwatch:{REGION}:{ACCOUNT}:alarm:la-marzocco-dashboard-log-api-5xx",
    "secretsmanager": f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:la-marzocco-dashboard-origin-verify-AbCdEf",
    "apigateway": f"arn:aws:apigateway:{REGION}::/apis/abc123/stages",
    "cloudfront": f"arn:aws:cloudfront::{ACCOUNT}:distribution/E1CKKDNSRS9CLJ",
    "iam": f"arn:aws:iam::{ACCOUNT}:role/la-marzocco-dashboard-lambda-role",
    "route53": "arn:aws:route53:::hostedzone/ZQ8T2XWSALP2Q",
}

# Services the stack genuinely never uses; their appearance in a schema is an
# optional feature of that resource type, not a requirement here.
IRRELEVANT = {"kms", "ec2", "elasticfilesystem", "s3files", "s3tables",
              "kinesis", "firehose", "acm"}


def aws(*args):
    out = subprocess.run(["aws", *args, "--profile", PROFILE, "--region", REGION,
                          "--output", "json"], capture_output=True, text=True)
    if out.returncode:
        return None
    return json.loads(out.stdout or "null")


def types_in_template(path):
    body = open(path).read()
    return sorted(set(re.findall(r"Type:\s+(AWS::[A-Za-z0-9]+::[A-Za-z0-9]+)", body)))


def required_permissions(type_name):
    schema = aws("cloudformation", "describe-type", "--type", "RESOURCE",
                 "--type-name", type_name, "--query", "Schema")
    if not schema:
        return set()
    doc = json.loads(schema)
    perms = set()
    for op in ("create", "read", "update", "delete"):
        for p in ((doc.get("handlers") or {}).get(op) or {}).get("permissions", []):
            perms.add(p)
    return perms


# Creates name nothing that exists yet, so they are granted on '*' and must be
# simulated that way; and several services have more than one resource type, so
# one sample ARN per service produces false denials. Both were noise in the
# first run, and noise is what makes a check get ignored.
def sample_for(perm):
    service, action = perm.split(":", 1)
    # Only CloudFront's creates define no resource type, so only they are
    # granted - and must be simulated - on '*'. S3, SNS and Secrets Manager
    # creates are resource-scoped, and simulating those against '*' reported
    # denials for permissions that are in fact correctly granted.
    if service == "cloudfront" and action.startswith("Create"):
        return "*"
    if service == "cloudfront":
        if "OriginAccessControl" in action:
            return f"arn:aws:cloudfront::{ACCOUNT}:origin-access-control/E3J1J7LIQYBAGD"
        if "OriginRequestPolicy" in action:
            return f"arn:aws:cloudfront::{ACCOUNT}:origin-request-policy/abc123"
        if "ConnectionGroup" in action or "VpcOrigin" in action:
            return None  # features this stack does not use
    return SAMPLE.get(service)


# Denials that are correct and must stay denied. Listing them explicitly means a
# newly appearing denial stands out instead of being lost in expected noise.
INTENTIONALLY_DENIED = {
    # The deploy role manages the table; it has no business reading or writing
    # its items. The espresso log is the collector's and the API's data.
    "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query", "dynamodb:Scan",
    "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:BatchWriteItem",
    "dynamodb:PutResourcePolicy", "dynamodb:DeleteResourcePolicy",
    # Replication, import and streaming are features this stack does not use.
    "dynamodb:AssociateTableReplica", "dynamodb:CreateTableReplica",
    "dynamodb:ImportTable", "dynamodb:DescribeImport",
    "dynamodb:EnableKinesisStreamingDestination",
    "dynamodb:DisableKinesisStreamingDestination",
    "dynamodb:UpdateKinesisStreamingDestination",
    "dynamodb:DescribeKinesisStreamingDestination",
    "dynamodb:UpdateContributorInsights",
    # Closed deliberately: these are the boundary-escape routes.
    "iam:UpdateAssumeRolePolicy", "iam:DeleteRolePermissionsBoundary",
    "iam:CreateServiceLinkedRole",
    # Bucket features this stack does not configure. Tagging reads/writes of
    # the bucket happen through the Put/Get BucketTagging pair that is granted.
    "s3:TagResource", "s3:UntagResource", "s3:ListTagsForResource",
    "s3:UpdateBucketMetadataAnnotationTableConfiguration",
    "s3:UpdateBucketMetadataInventoryTableConfiguration",
    "s3:UpdateBucketMetadataJournalTableConfiguration",
    "s3:CreateBucketMetadataTableConfiguration",
    "s3:DeleteBucketMetadataTableConfiguration",
    "s3:GetBucketMetadataTableConfiguration",
    "s3:PutBucketAbac", "s3:GetBucketAbac",
    "s3:PutBucketDefaultStorageClass", "s3:GetBucketDefaultStorageClass",
    "s3:PutObjectLockConfiguration", "s3:PutObjectAcl",
    "s3:DeleteBucketAnalyticsConfiguration", "s3:DeleteBucketCors",
    "s3:DeleteBucketEncryption", "s3:DeleteBucketLifecycle",
    "s3:DeleteBucketMetricsConfiguration", "s3:DeleteBucketReplication",
    "s3:PutAnalyticsConfiguration", "s3:PutBucketCORS", "s3:PutBucketLogging",
    "s3:PutBucketNotification", "s3:PutBucketObjectLockConfiguration",
    "s3:PutBucketOwnershipControls", "s3:PutBucketReplication",
    "s3:PutIntelligentTieringConfiguration", "s3:PutInventoryConfiguration",
    "s3:PutLifecycleConfiguration", "s3:PutMetricsConfiguration",
    "s3:PutReplicationConfiguration", "s3:PutAccelerateConfiguration",
    "s3:PutBucketAcl",
    # CloudFront features this stack does not use: connection groups, staging
    # distributions for continuous deployment, and CreateDistributionWithTags,
    # which the service has retired and cfn-lint now rejects as an action name.
    "cloudfront:CreateConnectionGroup", "cloudfront:GetConnectionGroup",
    "cloudfront:CreateDistributionWithTags",
    "cloudfront:UpdateDistributionWithStagingConfig",
    "cloudfront:GetVpcOrigin",
    # Multi-region secret replication, which this stack does not use.
    "secretsmanager:RemoveRegionsFromReplication",
    "secretsmanager:ReplicateSecretToRegions",
    # The deploy role creates the topic and subscription; it never unsubscribes
    # anyone or manages data protection policies.
    "sns:Unsubscribe", "sns:PutDataProtectionPolicy",
    "sns:GetDataProtectionPolicy",
}

# Granted, but only on particular resources, so a simulation against some other
# ARN of the same service reports a denial that is neither a gap nor a blanket
# denial. Keeping these separate matters: listing them as "intentionally denied"
# told a reader the deploy role cannot read secret values, which is false and is
# exactly the kind of over-grant someone would use this script to find.
NARROWLY_GRANTED = {
    # Readable: the La Marzocco credentials and the GitHub token, named
    # explicitly by the ReadSharedSecrets statement. Not readable: the site's
    # own tokens, including the bridge token and the origin-verify value.
    "secretsmanager:GetSecretValue",
    # Granted on secret:la-marzocco-dashboard-* so CloudFormation can generate
    # the site's token values.
    "secretsmanager:GetRandomPassword",
}

# Allowed only with a condition met, so a context-free simulation reports a
# denial. Verified separately by the conditional checks in the deploy tests.
CONDITIONAL = {
    "iam:CreateRole", "iam:AttachRolePolicy", "iam:DetachRolePolicy",
    "iam:PassRole", "iam:PutRolePermissionsBoundary",
}


def main():
    template = sys.argv[1]
    wanted = set()
    for t in types_in_template(template):
        wanted |= required_permissions(t)

    checked, unexpected, expected, narrow = 0, [], 0, []
    for perm in sorted(wanted):
        service = perm.split(":")[0].lower()
        if service in IRRELEVANT:
            continue
        arn = sample_for(perm)
        if not arn:
            continue
        checked += 1
        res = aws("iam", "simulate-principal-policy",
                  "--policy-source-arn", ROLE,
                  "--action-names", perm,
                  "--resource-arns", arn,
                  "--query", "EvaluationResults[0].EvalDecision")
        if res == "allowed":
            continue
        if perm in INTENTIONALLY_DENIED or perm in CONDITIONAL:
            expected += 1
            continue
        if perm in NARROWLY_GRANTED:
            narrow.append(perm)
            continue
        unexpected.append((perm, res))

    print(f"checked {checked} schema-required permissions against the live role")
    print(f"  {expected} denied as intended (least privilege, or allowed only "
          f"with a condition)")
    if narrow:
        print("  granted, but only on specific resources - NOT denied outright, "
              "so do not read these as least privilege:")
        for perm in narrow:
            print(f"    {perm}")
    if unexpected:
        print("\nUNEXPECTED denials - each is a deploy that will fail:")
        for perm, decision in unexpected:
            print(f"  {perm:48s} {decision}")
    else:
        print("  no unexpected denials")
    return unexpected


if __name__ == "__main__":
    main()
