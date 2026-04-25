#!/usr/bin/env bash
# Reverse infra/lambda/provision.sh for clean development rebuilds.
# Does NOT empty the S3 bucket by default — pass --delete-bucket to also empty
# and remove it. Secrets are left in place.
set -euo pipefail

REGION="${REGION:-us-east-1}"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
BUCKET="user360-${ACCOUNT_ID}"
DELETE_BUCKET=0
[ "${1:-}" = "--delete-bucket" ] && DELETE_BUCKET=1

ignore() { "$@" 2>/dev/null || true; }

ignore aws events remove-targets --rule user360-nightly --ids 1
ignore aws events delete-rule --name user360-nightly

for fn in user360-sync user360-refresh-user; do
  ignore aws cloudwatch delete-alarms --alarm-names "${fn}-errors"
  ignore aws lambda delete-function --function-name "$fn"
done

# Delete all layer versions
for v in $(aws lambda list-layer-versions --layer-name user360-deps --query 'LayerVersions[].Version' --output text 2>/dev/null); do
  ignore aws lambda delete-layer-version --layer-name user360-deps --version-number "$v"
done

ignore aws iam delete-role-policy --role-name user360-lambda-role --policy-name user360-lambda-role-perms
ignore aws iam delete-role --role-name user360-lambda-role

ignore aws iam remove-role-from-instance-profile --instance-profile-name user360-ec2-profile --role-name user360-ec2-role
ignore aws iam delete-instance-profile --instance-profile-name user360-ec2-profile
ignore aws iam delete-role-policy --role-name user360-ec2-role --policy-name user360-ec2-perms
ignore aws iam delete-role --role-name user360-ec2-role

ignore aws iam delete-policy --policy-arn "arn:aws:iam::${ACCOUNT_ID}:policy/user360-cli-policy"

TOPIC_ARN="arn:aws:sns:${REGION}:${ACCOUNT_ID}:user360-alerts"
ignore aws sns delete-topic --topic-arn "$TOPIC_ARN"

if [ "$DELETE_BUCKET" -eq 1 ]; then
  ignore aws s3 rm "s3://$BUCKET" --recursive
  ignore aws s3api delete-bucket --bucket "$BUCKET"
fi
echo "teardown complete"
