#!/usr/bin/env bash
# Idempotent provisioner for the user360 AWS infrastructure.
# Re-run any time; existing resources are left in place. New resources are added.
#
# Required env: AWS_PROFILE (or default creds); REGION (default us-east-1); ALERT_EMAIL (for SNS).
set -euo pipefail

REGION="${REGION:-us-east-1}"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
BUCKET="user360-${ACCOUNT_ID}"
ROLE_NAME="user360-lambda-role"
LAYER_NAME="user360-deps"
SYNC_FN="user360-sync"
REFRESH_FN="user360-refresh-user"
ALARM_TOPIC="user360-alerts"
RULE_NAME="user360-nightly"
HERE="$(cd "$(dirname "$0")" && pwd)"

export BUCKET ACCOUNT_ID

ok() { echo "[ok]  $*"; }
step() { echo; echo "==> $*"; }
or_exists() { "$@" 2>&1 | grep -v -E "(EntityAlreadyExists|BucketAlreadyOwnedByYou|ResourceAlreadyExistsException|already exists)" || true; }

step "S3 bucket"
or_exists aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
  $( [ "$REGION" != "us-east-1" ] && printf -- "--create-bucket-configuration LocationConstraint=%s" "$REGION" )
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" --lifecycle-configuration '{
  "Rules": [
    {"ID": "snapshots-glacier", "Status": "Enabled", "Filter": {"Prefix": "snapshots/"},
     "Transitions": [{"Days": 365, "StorageClass": "GLACIER"}, {"Days": 730, "StorageClass": "DEEP_ARCHIVE"}]},
    {"ID": "raw-expire", "Status": "Enabled", "Filter": {"Prefix": "raw/"}, "Expiration": {"Days": 90}}
  ]
}'
ok "bucket $BUCKET configured"

step "Secrets Manager entries (created empty if missing)"
for s in user360/okta user360/freshservice user360/jira user360/kandji; do
  or_exists aws secretsmanager create-secret --name "$s" --secret-string '{}'
done
ok "secrets present"

step "Lambda role"
or_exists aws iam create-role --role-name "$ROLE_NAME" --assume-role-policy-document "file://$HERE/policies/lambda-role-trust.json"
envsubst < "$HERE/policies/lambda-role-permissions.json" > /tmp/perms.json
aws iam put-role-policy --role-name "$ROLE_NAME" --policy-name "$ROLE_NAME-perms" --policy-document file:///tmp/perms.json
ROLE_ARN="$(aws iam get-role --role-name "$ROLE_NAME" --query Role.Arn --output text)"
ok "$ROLE_ARN"

step "Lambda layer"
if [ ! -f "$HERE/lambda-layer/layer.zip" ]; then bash "$HERE/lambda-layer/build.sh"; fi
LAYER_VERSION_ARN="$(aws lambda publish-layer-version \
  --layer-name "$LAYER_NAME" \
  --compatible-runtimes python3.12 \
  --compatible-architectures x86_64 \
  --zip-file "fileb://$HERE/lambda-layer/layer.zip" \
  --query LayerVersionArn --output text)"
ok "$LAYER_VERSION_ARN"

step "Function code package"
PKG="$HERE/code.zip"; rm -f "$PKG"
( cd "$HERE/../.." && zip -qr "$PKG" src/user360 -x '*.pyc' '*/__pycache__/*' )

step "user360-sync Lambda"
if aws lambda get-function --function-name "$SYNC_FN" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$SYNC_FN" --zip-file "fileb://$PKG"
  aws lambda wait function-updated --function-name "$SYNC_FN"
  aws lambda update-function-configuration --function-name "$SYNC_FN" \
    --handler user360.handlers.sync_all.handler --runtime python3.12 \
    --timeout 840 --memory-size 1024 --layers "$LAYER_VERSION_ARN" \
    --environment "Variables={USER360_BUCKET=$BUCKET}"
else
  aws lambda create-function --function-name "$SYNC_FN" \
    --runtime python3.12 --role "$ROLE_ARN" \
    --handler user360.handlers.sync_all.handler \
    --timeout 840 --memory-size 1024 --layers "$LAYER_VERSION_ARN" \
    --environment "Variables={USER360_BUCKET=$BUCKET}" \
    --zip-file "fileb://$PKG"
fi
ok "$SYNC_FN"

step "user360-refresh-user Lambda"
if aws lambda get-function --function-name "$REFRESH_FN" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$REFRESH_FN" --zip-file "fileb://$PKG"
  aws lambda wait function-updated --function-name "$REFRESH_FN"
  aws lambda update-function-configuration --function-name "$REFRESH_FN" \
    --handler user360.handlers.refresh_user.handler --runtime python3.12 \
    --timeout 60 --memory-size 512 --layers "$LAYER_VERSION_ARN" \
    --environment "Variables={USER360_BUCKET=$BUCKET}"
else
  aws lambda create-function --function-name "$REFRESH_FN" \
    --runtime python3.12 --role "$ROLE_ARN" \
    --handler user360.handlers.refresh_user.handler \
    --timeout 60 --memory-size 512 --layers "$LAYER_VERSION_ARN" \
    --environment "Variables={USER360_BUCKET=$BUCKET}" \
    --zip-file "fileb://$PKG"
fi
ok "$REFRESH_FN"

step "EventBridge nightly rule"
or_exists aws events put-rule --name "$RULE_NAME" --schedule-expression "cron(0 3 * * ? *)" --state ENABLED
SYNC_ARN="$(aws lambda get-function --function-name "$SYNC_FN" --query Configuration.FunctionArn --output text)"
or_exists aws lambda add-permission --function-name "$SYNC_FN" --statement-id evb-nightly \
  --action lambda:InvokeFunction --principal events.amazonaws.com \
  --source-arn "arn:aws:events:$REGION:$ACCOUNT_ID:rule/$RULE_NAME"
aws events put-targets --rule "$RULE_NAME" --targets "Id=1,Arn=$SYNC_ARN"
ok "nightly cron set"

step "SNS alarm topic"
TOPIC_ARN="$(aws sns create-topic --name "$ALARM_TOPIC" --query TopicArn --output text)"
if [ -n "${ALERT_EMAIL:-}" ]; then
  or_exists aws sns subscribe --topic-arn "$TOPIC_ARN" --protocol email --notification-endpoint "$ALERT_EMAIL"
fi
for fn in "$SYNC_FN" "$REFRESH_FN"; do
  aws cloudwatch put-metric-alarm \
    --alarm-name "${fn}-errors" --metric-name Errors --namespace AWS/Lambda \
    --statistic Sum --period 300 --threshold 1 --comparison-operator GreaterThanOrEqualToThreshold \
    --evaluation-periods 1 --treat-missing-data notBreaching \
    --dimensions "Name=FunctionName,Value=$fn" --alarm-actions "$TOPIC_ARN"
done
ok "alarms set"

step "CLI IAM policy"
envsubst < "$HERE/policies/cli-policy.json" > /tmp/cli.json
or_exists aws iam create-policy --policy-name user360-cli-policy --policy-document file:///tmp/cli.json
echo "Attach manually: aws iam attach-user-policy --user-name <you> --policy-arn arn:aws:iam::$ACCOUNT_ID:policy/user360-cli-policy"

step "EC2 role + instance profile"
or_exists aws iam create-role --role-name user360-ec2-role --assume-role-policy-document "file://$HERE/policies/ec2-role-trust.json"
envsubst < "$HERE/policies/ec2-role-permissions.json" > /tmp/ec2.json
aws iam put-role-policy --role-name user360-ec2-role --policy-name user360-ec2-perms --policy-document file:///tmp/ec2.json
or_exists aws iam create-instance-profile --instance-profile-name user360-ec2-profile
or_exists aws iam add-role-to-instance-profile --instance-profile-name user360-ec2-profile --role-name user360-ec2-role
echo
echo "Attach to EC2 manually:"
echo "  aws ec2 associate-iam-instance-profile --instance-id <i-...> --iam-instance-profile Name=user360-ec2-profile"
ok "EC2 IAM ready"

echo
echo "DONE. Bucket=$BUCKET   Lambdas=$SYNC_FN, $REFRESH_FN"
