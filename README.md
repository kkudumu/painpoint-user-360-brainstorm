# user360

user360 is a read-only IT data aggregation system for the IT team. Given an Okta user, it surfaces
everything the team needs to know about that person — their identity, assigned hardware, ticket
history, and active Jira work — in a single view. It joins four authoritative sources (Okta,
Freshservice, Jira, and Kandji) on email address, stores daily snapshots as Parquet files on S3,
and exposes the data through both a Click CLI for engineers and a Streamlit dashboard for helpdesk
staff. An on-demand single-user refresh Lambda keeps per-user data current without waiting for the
nightly sync. The same data store feeds a trends layer for fleet-wide and department-level analysis.

---

## Status

Both phases are implemented and passing.

- **Phase 1** — per-user lookups: identity, devices, tickets, Jira issues, on-demand refresh.
- **Phase 2** — trends: ticket volume by department/week, fleet device-age histogram, per-user
  ticket vs device-age correlation.
- **72 tests passing** (moto-backed, no real AWS calls).
- Production-ready for the design's intended scale of 200–2000 users.

---

## Architecture at a glance

```
  Okta ──────────────┐
  Freshservice ───────┤  fetch_all()    ┌────────────────────────┐
  Jira ───────────────┼────────────────►│  user360-sync (Lambda) │
  Kandji ─────────────┘                 │  1024 MB · 14 min      │
                                        │  nightly @ 03:00 UTC   │
                                        └──────────┬─────────────┘
                                                   │ writes Parquet
                                                   ▼
                                        ┌────────────────────────┐
                                        │   S3 (user360 bucket)  │
                                        │  snapshots/dt=…/       │
                                        │  live/{table}/{email}  │
                                        │  raw/{source}/dt=…/    │
                                        └────────────────────────┘
                                           │           │        │
                          ┌────────────────┘           │        └──────────────┐
                          ▼                            ▼                       ▼
              ┌─────────────────────┐    ┌────────────────────┐   ┌───────────────────────┐
              │ user360-refresh-    │    │  user360 CLI       │   │  Streamlit Dashboard  │
              │ user (Lambda)       │    │  (local Python)    │   │  EC2 t3.small         │
              │ 512 MB · 60 s       │    │                    │   │  Caddy + oauth2-proxy │
              └─────────────────────┘    └────────────────────┘   └───────────────────────┘
                      ▲                          │                          │
                      └──────────────────────────┴──────────────────────────┘
                                invoked on every lookup
```

The system has three planes:

**Compute** runs on AWS Lambda. `user360-sync` does the nightly bulk pull from all four sources.
`user360-refresh-user` handles on-demand single-user refreshes, fetching all four sources in
parallel, and is invoked synchronously by both the CLI and the dashboard on every lookup.

**Storage** is S3. Daily snapshots are immutable Parquet files under `snapshots/dt=YYYY-MM-DD/`.
On-demand refreshes write small per-email Parquet overlays under `live/`. Raw API responses are
gzipped under `raw/` for audit and replay. Snapshots older than 365 days transition to Glacier;
raw responses expire after 90 days. Live overlays are deleted at the start of each nightly sync.

**Access** is split between a local Click CLI (engineer-friendly, scriptable) and a Streamlit
dashboard hosted on a long-running EC2 instance behind Caddy and oauth2-proxy with Okta OIDC.
Both share the same `lookup_user()` function in `storage/duckdb_query.py`, so behavior cannot
drift between the two front ends. Neither front end has access to source API credentials.

**Read rule (one-liner):** a live overlay for `{table}/{email}` takes precedence over the latest
snapshot if and only if its `LastModified` timestamp is >= the snapshot's write time.

---

## Quickstart (local development)

### Prerequisites

- Python 3.12+
- Docker (for the Lambda layer build in `infra/lambda/lambda-layer/build.sh`)
- AWS CLI v2 with SSO configured (`aws configure sso`)
- `gh` (GitHub CLI, optional but useful)

### Install and run tests

```bash
# install the package and dev dependencies
make install          # pip install -e ".[dev]"

# run the test suite (moto-backed, no real AWS calls)
make test             # pytest -v

# lint
make lint             # ruff check src tests
```

Tests run fully offline. moto intercepts all boto3 calls; respx intercepts all httpx calls to the
four source APIs. No AWS credentials or API tokens are needed to run the test suite.

---

## Setting up AWS infrastructure

All AWS resources are created by `infra/lambda/provision.sh`. The script is idempotent — re-run it
at any time; existing resources are left in place and new ones are added.

### What the provisioner creates (in order)

```bash
export AWS_PROFILE=your-sso-profile
export REGION=us-east-1
export ALERT_EMAIL=ops@example.com
bash infra/lambda/provision.sh
```

1. **S3 bucket** `user360-{account-id}` — private, versioning enabled, lifecycle policies:
   snapshots transition to Glacier after 365 days and Deep Archive after 730 days; raw responses
   expire after 90 days.
2. **Secrets Manager entries** — `user360/okta`, `user360/freshservice`, `user360/jira`,
   `user360/kandji` (created empty; values populated manually next).
3. **IAM role** `user360-lambda-role` — can read the four secrets, read/write under the bucket
   prefix, and write CloudWatch logs.
4. **Lambda layer** `user360-deps` — built with Docker for Linux/x86_64 compatibility from
   `infra/lambda/lambda-layer/requirements.txt`.
5. **Lambda function** `user360-sync` — 1024 MB, 14-minute timeout, Python 3.12.
6. **Lambda function** `user360-refresh-user` — 512 MB, 60-second timeout, Python 3.12.
7. **EventBridge rule** `user360-nightly` targeting `user360-sync` at `cron(0 3 * * ? *)`.
8. **SNS topic** `user360-alerts` and **CloudWatch alarms** on Lambda errors for both functions.
9. **IAM policy** `user360-cli-policy` — S3 read on the bucket, `lambda:InvokeFunction` on both
   Lambdas. No Secrets Manager access.
10. **IAM role** `user360-ec2-role` and instance profile `user360-ec2-profile`.

### Populate the four secrets

The provisioner creates the secrets empty. Fill them in after provisioning:

```bash
aws secretsmanager put-secret-value \
  --secret-id user360/okta \
  --secret-string '{"domain":"company.okta.com","token":"00T..."}'

aws secretsmanager put-secret-value \
  --secret-id user360/freshservice \
  --secret-string '{"domain":"company.freshservice.com","api_key":"..."}'

aws secretsmanager put-secret-value \
  --secret-id user360/jira \
  --secret-string '{"domain":"company.atlassian.net","email":"svc@company.com","api_token":"..."}'

aws secretsmanager put-secret-value \
  --secret-id user360/kandji \
  --secret-string '{"subdomain":"company","token":"..."}'
```

### Attach the EC2 instance profile

The provisioner prints the exact command; it looks like:

```bash
aws ec2 associate-iam-instance-profile \
  --instance-id i-0abc123def456 \
  --iam-instance-profile Name=user360-ec2-profile
```

### Attach the CLI policy to your IAM identity

```bash
aws iam attach-user-policy \
  --user-name <your-iam-user> \
  --policy-arn arn:aws:iam::<account-id>:policy/user360-cli-policy
```

Or attach it to your SSO permission set's inline policy if you use IAM Identity Center.

### Teardown

```bash
bash infra/lambda/teardown.sh                  # remove Lambdas, roles, EventBridge, alarms
bash infra/lambda/teardown.sh --delete-bucket  # also empty and remove the S3 bucket
```

---

## Deploying the dashboard

### One-time setup on the EC2 box

SSH to the box via SSM and run the following as root. `install-once.sh` installs Caddy,
oauth2-proxy, creates the `user360` system user, and sets up the Python venv.

**Before running the script**, you must populate the two env files. The script will bail if it
detects placeholder values.

```bash
# On the EC2 box (via `aws ssm start-session --target i-0abc123def`)
cd /opt/user360   # deploy.sh will have synced this directory

# Copy and edit the env file templates
sudo install -m 0600 -o root /opt/user360/infra/ec2/oauth2-proxy.env.example \
  /etc/user360/oauth2-proxy.env
sudo install -m 0600 -o root /opt/user360/infra/ec2/streamlit.env.example \
  /etc/user360/streamlit.env

sudo $EDITOR /etc/user360/oauth2-proxy.env
sudo $EDITOR /etc/user360/streamlit.env

sudo chown oauth2-proxy /etc/user360/oauth2-proxy.env
sudo chown user360      /etc/user360/streamlit.env

sudo bash /opt/user360/infra/ec2/install-once.sh
```

### `oauth2-proxy.env` variables

| Variable | Description |
|---|---|
| `USER360_HOSTNAME` | The public hostname, e.g. `user360.company.com`. Caddy uses this for TLS. |
| `OIDC_ISSUER_URL` | Okta OIDC issuer, e.g. `https://company.okta.com/oauth2/default`. |
| `OIDC_CLIENT_ID` | Client ID of the Okta OIDC application. |
| `OIDC_CLIENT_SECRET` | Client secret from the Okta OIDC application. |
| `OKTA_ALLOWED_GROUP` | Okta group whose members are admitted. Default: `it-team`. |
| `COOKIE_SECRET` | 32-byte random string for cookie signing. Generate: `python -c "import secrets; print(secrets.token_urlsafe(32))"`. |

### `streamlit.env` variables

| Variable | Description |
|---|---|
| `USER360_BUCKET` | The S3 bucket name, e.g. `user360-123456789012`. |
| `AWS_DEFAULT_REGION` | Region where the bucket and Lambdas live. Default: `us-east-1`. |

### Subsequent deploys from your laptop

```bash
export USER360_INSTANCE_ID=i-0abc123def
make deploy
```

`make deploy` runs `infra/ec2/deploy.sh`, which:
1. Opens an SSM port-forward tunnel from `localhost:2222` to port 22 on the instance.
2. rsyncs `src/`, `infra/`, and `pyproject.toml` to `/opt/user360/` on the box, excluding
   `__pycache__` and `.pyc` files.
3. Runs `pip install -e /opt/user360` inside the `user360` venv.
4. Runs `systemctl restart streamlit`.

No SSH keys are stored in CI or on the laptop. Access goes through SSM.

---

## Using the CLI

Set the required environment variables:

```bash
export AWS_PROFILE=your-sso-profile
export USER360_BUCKET=user360-123456789012
```

### `user360 status`

Shows the latest snapshot date, age, and per-source health.

```bash
user360 status
```

```
latest snapshot: 2026-04-25 (4.2h ago)

  okta           OK    rows=1847
  freshservice   OK    rows=12043
  jira           OK    rows=4821
  kandji         OK    rows=1903
```

If the snapshot is older than 36 hours, a yellow warning is printed. If a source failed,
its line is printed in red with the error message.

### `user360 lookup <email>`

Invokes `user360-refresh-user` for a live pull from all four sources, then displays the full
profile.

```bash
user360 lookup jane.doe@company.com
```

```
=== Identity ===
  Email:      jane.doe@company.com
  Name:       Jane Doe
  Status:     ACTIVE
  Department: Engineering
  Title:      Senior Software Engineer
  Location:   New York
  Manager:    bob.smith@company.com
  Groups:     everyone, engineering, it-team

=== Devices (1) ===
  C02X4ABCDEF    MacBook Pro 16in    14.4.1     compliance=pass

=== Tickets (last 10) ===
  #    48291  Resolved   Medium   VPN client crashing on macOS 14
  #    51024  Open       High     Cannot access staging environment

=== Active Jira Issues (up to 10) ===
  ENG-4421      In Progress    Medium   Platform
  OPS-887       To Do          Low      IT Operations

snapshot=2026-04-25  refreshed_at=2026-04-25T07:14:02+00:00
```

### `user360 lookup <email> --no-refresh --json`

Skips the on-demand refresh (no Lambda invocation, no API calls) and returns the latest
snapshot data as JSON. Useful for scripting.

```bash
user360 lookup jane.doe@company.com --no-refresh --json
```

```json
{
  "users": { "email": "jane.doe@company.com", "status": "ACTIVE", ... },
  "tickets": [ { "ticket_id": "48291", "status": "Resolved", ... }, ... ],
  "issues": [ ... ],
  "devices": [ ... ],
  "snapshot_date": "2026-04-25",
  "refreshed_at": null,
  "warnings": []
}
```

### `user360 sync`

Manually triggers `user360-sync` and waits for it to complete (up to 14 minutes).

```bash
user360 sync
```

```
OK
  okta           OK rows=1847
  freshservice   OK rows=12043
  jira           OK rows=4821
  kandji         OK rows=1903
```

### `user360 trends ticket-volume --period 90`

Ticket volume by department per ISO week, over the last N days.

```bash
user360 trends ticket-volume --period 90
```

```
Ticket volume by department, last 90d:
  department           week       count
  Engineering          2026-W12   43
  Engineering          2026-W13   51
  Sales                2026-W12   18
  Sales                2026-W13   22
```

### `user360 trends device-age --bucket-months 6`

ASCII histogram of fleet enrollment age.

```bash
user360 trends device-age --bucket-months 6
```

```
Device fleet age histogram:
      0-6mo   314  ████████████████████████████████████████
     6-12mo   248  ████████████████████████████████
    12-18mo   187  ████████████████████████
    18-24mo    92  ████████████
    24-30mo    62  ████████
```

### `user360 trends correlate --period 90`

Per-user pairs of (tickets-in-period, device-age-months), sorted by email.

```bash
user360 trends correlate --period 90
```

```
Tickets per user vs device age:
  email                               dept         tickets  age_mo
  alice.chen@company.com              Engineering        7      14
  bob.smith@company.com               IT                 2       6
  carol.white@company.com             Sales             12      29
```

---

## Using the dashboard

The dashboard is a three-page Streamlit app at `https://user360.<your-domain>`. Access requires
membership in the configured Okta group (default: `it-team`). Unauthenticated requests redirect
to Okta.

### Lookup page

Enter a work email in the search box. By default the "Refresh on-demand" checkbox is checked,
which invokes `user360-refresh-user` before rendering. Uncheck it to use the latest snapshot
without an API call.

The selected user view is split into four tabs:

| Tab | Contents |
|---|---|
| **Profile** | Okta fields: name, status, department, title, location, manager, hire date, group memberships. |
| **Devices** | Kandji rows: model, serial number, OS version, last check-in, compliance status, asset tag, blueprint. |
| **Tickets** | Freshservice tickets (last 90 days by default), with status and priority. Deep links to Freshservice. |
| **Projects** | Active and recently resolved Jira issues. Deep links to Jira. |

A caption below the tabs shows the snapshot date and, when a refresh happened, the refresh
timestamp. If the snapshot is older than 36 hours, a red error banner appears at the top of
the page.

### Trends page

Three tabs driven by the same aggregation functions used by the CLI:

- **Ticket volume** — bar chart of tickets per department per week, with a lookback slider.
- **Device age** — bar chart of fleet by enrollment age bucket, with a bucket-width slider.
- **Correlation** — scatter plot of tickets vs device age per user, with a lookback slider.

Each tab has a "Download CSV" button.

### Status page

Shows the latest snapshot date, how many hours ago it ran, and per-source row counts or error
messages. A "Trigger sync now" button invokes `user360-sync` synchronously.

---

## Data model

Email is lowercased at ingest and is the join key across all tables. There are no foreign-key
constraints; joins happen in Python at query time.

### `users` (spine — one row per Okta user)

| Field | Type | Notes |
|---|---|---|
| `okta_user_id` | string | Okta internal ID |
| `email` | string | Lowercased; join key |
| `first_name`, `last_name` | string | |
| `status` | string | `ACTIVE`, `SUSPENDED`, etc. |
| `manager_email` | string | Resolved from Okta `managerId` during `sync_all` |
| `department`, `title`, `location` | string | Okta profile |
| `hire_date` | date32 | |
| `okta_groups` | list\<string\> | |
| `freshservice_requester_id` | string (nullable) | Resolved by email match |
| `jira_account_id` | string (nullable) | Resolved by email match |
| `kandji_user_id` | string (nullable) | Resolved by email match |
| `synced_at` | timestamp(us, UTC) | Wall clock at row write |

### `tickets` (Freshservice — last 12 months)

| Field | Type |
|---|---|
| `ticket_id` | string |
| `requester_email` | string |
| `subject` | string |
| `status`, `priority`, `category`, `group_name`, `agent_email` | string |
| `created_at`, `resolved_at` | timestamp(us, UTC) |
| `sla_breached` | bool |
| `tags` | list\<string\> |

### `issues` (Jira — last 12 months)

| Field | Type |
|---|---|
| `issue_key`, `project_key`, `project_name` | string |
| `assignee_email`, `reporter_email` | string |
| `status`, `issue_type`, `priority` | string |
| `created_at`, `updated_at`, `resolved_at` | timestamp(us, UTC) |
| `labels` | list\<string\> |

### `devices` (Kandji)

| Field | Type |
|---|---|
| `device_id`, `serial_number` | string |
| `user_email` | string |
| `model`, `os_version`, `blueprint`, `asset_tag`, `compliance_status` | string |
| `last_check_in`, `enrollment_date` | timestamp(us, UTC) |

Schema source: `src/user360/storage/schemas.py`.

---

## Project layout

```
src/user360/
├── sources/
│   ├── base.py                  Source ABC + load_secret() helper (handlers only)
│   ├── okta.py                  Okta user + groups source
│   ├── freshservice.py          Freshservice ticket source
│   ├── jira.py                  Jira issue source
│   └── kandji.py                Kandji device source
├── storage/
│   ├── s3_layout.py             All S3 path helpers; single source of truth for key names
│   ├── schemas.py               Pyarrow schemas for the four tables
│   ├── parquet_writer.py        Schema-aware atomic write (upload to .tmp, then copy)
│   ├── duckdb_query.py          Live-overlay + snapshot merge rule; lookup_user()
│   └── trends.py                Phase 2 aggregations (ticket volume, device age, correlation)
├── handlers/
│   ├── sync_all.py              user360-sync Lambda entrypoint
│   └── refresh_user.py          user360-refresh-user Lambda entrypoint
├── cli/
│   ├── main.py                  Click group; registers all subcommands
│   ├── status.py                user360 status
│   ├── lookup.py                user360 lookup <email>
│   ├── sync.py                  user360 sync
│   └── trends.py                user360 trends (ticket-volume / device-age / correlate)
└── dashboard/
    ├── app.py                   Streamlit entrypoint (page config, title)
    ├── pages/
    │   ├── 1_Lookup.py          User search + tabbed profile view
    │   ├── 2_Trends.py          Ticket volume / device age / correlation tabs
    │   └── 3_Status.py          Snapshot health + manual sync trigger
    └── components/
        └── profile.py           Shared render_profile/devices/tickets/issues helpers

infra/
├── lambda/
│   ├── provision.sh             Idempotent provisioner (S3 → secrets → IAM → Lambda → EventBridge)
│   ├── teardown.sh              Reverse of provision.sh; --delete-bucket also removes S3
│   ├── lambda-layer/
│   │   ├── build.sh             Docker-based Linux/x86_64 layer build
│   │   └── requirements.txt     Layer deps (boto3, duckdb, pyarrow, httpx, …)
│   └── policies/
│       ├── lambda-role-trust.json      Trust policy for user360-lambda-role
│       ├── lambda-role-permissions.json  S3 R/W + Secrets Manager read + CloudWatch logs
│       ├── cli-policy.json             S3 read + lambda:Invoke; no Secrets Manager
│       ├── ec2-role-trust.json         Trust policy for user360-ec2-role
│       └── ec2-role-permissions.json   Same as cli-policy; applied to instance profile
└── ec2/
    ├── install-once.sh          One-time setup: Caddy, oauth2-proxy, venv, systemd units
    ├── deploy.sh                Subsequent deploys: SSM tunnel → rsync → pip install → restart
    ├── Caddyfile                Reverse proxy to oauth2-proxy on :4180; envsubst for hostname
    ├── streamlit.service        systemd unit for the dashboard (binds to 127.0.0.1:8501)
    ├── oauth2-proxy.service     systemd unit for oauth2-proxy
    ├── oauth2-proxy.cfg.tmpl    oauth2-proxy config template; rendered by install-once.sh
    ├── oauth2-proxy.env.example Env-file template; copy to /etc/user360/oauth2-proxy.env
    └── streamlit.env.example    Env-file template; copy to /etc/user360/streamlit.env

tests/
├── conftest.py                  Autouse fixture: moto AWS env isolation
├── fixtures/                    Real-shape API response fixtures for all four sources
│   ├── okta/    user.json, users_page1.json, users_page2.json, groups.json
│   ├── fs/      ticket.json, tickets_page1.json
│   ├── jira/    issue.json, search_page.json
│   └── kandji/  device.json, devices_page1.json
├── sources/     test_okta.py, test_freshservice.py, test_jira.py, test_kandji.py, test_base.py
├── storage/     test_s3_layout.py, test_parquet_writer.py, test_duckdb_query.py, test_trends.py
├── handlers/    test_sync_all.py, test_refresh_user.py
├── cli/         test_status.py, test_lookup.py, test_sync.py, test_trends.py
└── dashboard/   test_app.py
```

---

## Extending the system

### Adding a new source

1. **Subclass `Source`** in `src/user360/sources/your_source.py`. Set `source_name` (used as the
   S3 raw prefix and status key) and `table_name` (must match a schema in `schemas.py`).

2. **Implement the three abstract methods:**

   ```python
   def fetch_all(self) -> Iterator[dict]: ...      # yields raw records
   def fetch_one(self, email: str) -> Iterator[dict]: ...
   def transform(self, raw: dict) -> dict: ...     # raw → row matching the table schema
   ```

   Sources must not touch S3 or Secrets Manager. They receive their credentials as a `dict` via
   `__init__(self, secret: dict)`.

3. **Add a schema** to `src/user360/storage/schemas.py` and register it in `SCHEMA_BY_TABLE`.

4. **Register the source** in `_build_sources()` in both `handlers/sync_all.py` and
   `handlers/refresh_user.py`.

5. **Create a Secrets Manager entry** (`aws secretsmanager create-secret --name user360/your-source`)
   and add it to the Lambda role's permissions policy.

6. **Write tests**: fixture JSON under `tests/fixtures/your_source/`, unit tests under
   `tests/sources/test_your_source.py` using respx to intercept httpx calls.

### Adding a new trend

1. **Add a function** in `src/user360/storage/trends.py` that reads from S3 using pyarrow
   (not DuckDB httpfs — see the Testing section for why) and returns a list of dicts.

2. **Add a CLI subcommand** under `@trends.command(...)` in `src/user360/cli/trends.py`.

3. **Add a dashboard tab** in `src/user360/dashboard/pages/2_Trends.py` using `st.tabs`.

4. **Add a test** in `tests/storage/test_trends.py` using the moto-backed S3 fixture.

---

## Testing

Tests are organized per architectural layer:

```
tests/sources/    — transform and fetch logic per source (respx for HTTP mocking)
tests/storage/    — S3 path helpers, parquet writer, duckdb_query merge rule, trends
tests/handlers/   — sync_all and refresh_user against moto-backed S3 + Secrets Manager
tests/cli/        — CLI commands via Click's test runner, moto-backed
tests/dashboard/  — Streamlit app import smoke test
```

**The moto/DuckDB constraint.** DuckDB's `httpfs` extension issues raw HTTP requests directly to
the AWS S3 endpoint, bypassing moto's boto-layer interception. Reading Parquet files from a
moto-backed bucket via DuckDB httpfs would hit real AWS (or fail). For this reason, all Parquet
reads in `storage/duckdb_query.py` and `storage/trends.py` use `pyarrow` + `boto3` instead.
In production both paths produce identical results; the pyarrow path is used uniformly so
test and production behavior cannot diverge. DuckDB is retained as a connection handle for
API compatibility but does not issue any S3 requests.

**`tests/fixtures/`** contains real-shape API response JSON for all four sources, captured during
development. Source unit tests load these fixtures to verify transform logic without needing
live credentials.

Run the full suite:

```bash
make test           # pytest -v
```

Run a single test file:

```bash
pytest tests/handlers/test_sync_all.py -v
```

Run a single test by name:

```bash
pytest tests/storage/test_duckdb_query.py::test_live_overlay_takes_precedence -v
```

---

## Troubleshooting

**"Snapshot is older than 36h"**
The nightly sync failed or hasn't run yet. Check `_status.json` in S3:
```bash
aws s3 cp s3://user360-<account-id>/snapshots/dt=$(date -u +%F)/_status.json - | python -m json.tool
```
Then check CloudWatch Logs for the `user360-sync` function.

---

**"kandji refresh failed: ..."** (or any source refresh failure)
Usually a token or secret issue. Verify the secret in Secrets Manager:
```bash
aws secretsmanager get-secret-value --secret-id user360/kandji --query SecretString --output text
```
The Lambda role needs `secretsmanager:GetSecretValue` on that secret; verify the IAM policy if
the secret looks correct.

---

**"AWS credentials not found" or `NoCredentialProvider` error**
Run `aws configure sso` to set up an SSO profile, then export it:
```bash
export AWS_PROFILE=your-sso-profile
aws sso login
```
Do not use long-lived access keys on your laptop.

---

**"install-once.sh refuses to run" (exits with "edit env files first")**
The placeholder guard fired because `/etc/user360/oauth2-proxy.env` or
`/etc/user360/streamlit.env` still contain strings like `replace-with` or `your-aws-account-id`.
Edit both files fully before re-running the script.

---

**"Streamlit shows a blank Lookup page" or `KeyError: 'USER360_BUCKET'`**
The `USER360_BUCKET` environment variable is missing. On the EC2 box, check
`/etc/user360/streamlit.env` and confirm the `streamlit` systemd unit is loading it:
```bash
systemctl show streamlit | grep EnvironmentFile
systemctl restart streamlit
```

---

**DuckDB / httpfs errors in tests**
If you see `duckdb.IOException: HTTP Error` during tests, something is attempting to use DuckDB
httpfs against a moto-backed bucket. This should not happen in the current code — all S3 Parquet
reads go through pyarrow. Check that no new code has called `con.execute("SELECT ... FROM
read_parquet('s3://...')")` without going through the pyarrow helpers in `duckdb_query.py`.

---

## Cost

Rough order-of-magnitude at the design scale (200–2000 users), us-east-1:

| Resource | Estimate |
|---|---|
| Lambda — nightly sync | Negligible; 1 invocation/day × ~5 min at 1 GB ≈ $0.05/mo |
| Lambda — on-demand refresh | Depends on usage; 1000 invocations × 5 s at 512 MB ≈ $0.02/mo |
| S3 storage | ~tens of MB/day of Parquet; ~$0.50–2/mo before Glacier transition |
| S3 requests | Low; < $1/mo at normal usage |
| EC2 t3.small | ~$15/mo (on-demand); ~$7/mo (1-year reserved) |
| CloudWatch Logs | < $1/mo |
| **Approximate total** | **$20–40/mo** |

The dominant cost is the EC2 instance. Lambda and S3 costs are well within free-tier or
near-zero at this scale.

---

## Security model

- **Source credentials live only in Secrets Manager.** The Lambda role (`user360-lambda-role`)
  can read them. The CLI policy and the EC2 role cannot. Neither your laptop nor the EC2 instance
  ever sees Okta/Freshservice/Jira/Kandji tokens.
- **Dashboard auth:** oauth2-proxy enforces Okta OIDC authentication. Only members of the
  configured Okta group (`it-team` by default) can reach the dashboard. The group claim must be
  included in the Okta ID token.
- **All HTTP traffic terminates at Caddy** with a Let's Encrypt certificate. Port 80 redirects to
  443. There is no plaintext access path.
- **Streamlit binds to `127.0.0.1:8501` only.** It is not reachable from the network directly;
  all requests go through oauth2-proxy → Caddy.
- **No long-lived AWS credentials on the laptop.** All access goes through AWS SSO (`AWS_PROFILE`).
- **All four upstream integrations are read-only.** No writes to Okta, Freshservice, Jira, or
  Kandji are implemented or possible with the stored credentials.

---

## Roadmap

Known follow-ups that are out of scope for the current implementation:

- **DuckDB httpfs path for trends** — the current pyarrow scan loads the latest daily snapshot
  into memory, which is fine at 200–2000 users. A DuckDB httpfs scan over
  `snapshots/dt=*/tickets.parquet` with Hive partitioning would be more efficient when scanning
  a full year of history, but requires solving the moto interception problem (e.g. a testcontainers
  LocalStack fixture).
- **Per-source rate-limit metrics** — emit a CloudWatch metric when a source source hits its
  rate limit so engineers can see trends in API contention.
- **Slack/Teams SNS subscription** — the `user360-alerts` SNS topic exists; wiring it to a chat
  webhook is a one-line subscription addition.
- **Dashboard fleet view** — a page that shows the full device inventory or open-ticket counts
  without requiring the operator to search for a specific user first.

---

## License

See `LICENSE`. No `LICENSE` file is present in this repository yet; one should be added before
any broader distribution.

---

*For AI agents working in this codebase: see `ARCHITECTURE.md` for the component dependency
graph and `MEMORY.md` for session context and known constraints.*
