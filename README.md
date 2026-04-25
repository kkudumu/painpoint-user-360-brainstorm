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

Before running `install-once.sh`, populate the two env files on the box (the
script seeds templates but bails if it sees placeholder values):

```bash
sudo install -m 0600 -o root /opt/user360/infra/ec2/oauth2-proxy.env.example /etc/user360/oauth2-proxy.env
sudo install -m 0600 -o root /opt/user360/infra/ec2/streamlit.env.example /etc/user360/streamlit.env
sudo $EDITOR /etc/user360/oauth2-proxy.env  # set Okta domain, client id+secret, hostname, group, cookie secret
sudo $EDITOR /etc/user360/streamlit.env     # set USER360_BUCKET
sudo chown oauth2-proxy /etc/user360/oauth2-proxy.env
sudo chown user360 /etc/user360/streamlit.env
```

Subsequent deploys from your laptop:

```bash
export USER360_INSTANCE_ID=i-0abc123def
make deploy
```

## Trends (phase 2)

Same data store, same auth model:

```bash
user360 trends ticket-volume --period 90    # by department / week
user360 trends device-age --bucket-months 6 # ASCII histogram
user360 trends correlate --period 90        # tickets vs device age, per user
```

The dashboard's Trends tab in the sidebar shows the same data with charts and
CSV downloads.

## Teardown

```bash
bash infra/lambda/teardown.sh                 # leaves the bucket in place
bash infra/lambda/teardown.sh --delete-bucket # also empties + removes the bucket
```
