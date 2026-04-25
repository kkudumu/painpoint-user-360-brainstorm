# user360

Aggregated read-only source of truth for the IT team. Joins Okta + Freshservice + Jira + Kandji on email and exposes per-user lookups via a CLI and a Streamlit dashboard.

See [`docs/superpowers/specs/2026-04-25-user360-design.md`](docs/superpowers/specs/2026-04-25-user360-design.md) for the design and [`docs/superpowers/plans/2026-04-25-user360.md`](docs/superpowers/plans/2026-04-25-user360.md) for the implementation plan.

## Local setup

```bash
make install
make test
```

## Provision AWS

```bash
export AWS_PROFILE=your-sso-profile
export REGION=us-east-1
export ALERT_EMAIL=ops@example.com
bash infra/lambda/provision.sh
# then populate the secrets — values are NOT in this repo
aws secretsmanager put-secret-value --secret-id user360/okta          --secret-string '{"domain":"...","token":"..."}'
aws secretsmanager put-secret-value --secret-id user360/freshservice  --secret-string '{"domain":"...","api_key":"..."}'
aws secretsmanager put-secret-value --secret-id user360/jira          --secret-string '{"domain":"...","email":"...","api_token":"..."}'
aws secretsmanager put-secret-value --secret-id user360/kandji        --secret-string '{"subdomain":"...","token":"..."}'
```

## CLI

```bash
export USER360_BUCKET=user360-<account-id>
user360 status
user360 lookup person@example.com
user360 lookup person@example.com --no-refresh --json
user360 sync
```

## Dashboard

One-time on the EC2 box (via SSM session, as root):

```bash
bash /opt/user360/infra/ec2/install-once.sh
```

Subsequent deploys from your laptop:

```bash
export USER360_INSTANCE_ID=i-0abc123def
make deploy
```

## Teardown

```bash
bash infra/lambda/teardown.sh                 # leaves the bucket in place
bash infra/lambda/teardown.sh --delete-bucket # also empties + removes the bucket
```
