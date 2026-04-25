# ARCHITECTURE.md — user360 System Architecture

> AI-facing reference. Read this before touching code. Human-readable narrative lives in `README.md`.

---

## 1. Purpose

user360 is a read-only IT aggregation service that joins Okta, Freshservice, Jira, and Kandji on a shared email key to produce a per-user 360-degree view exposed via a Click CLI and a Streamlit dashboard. The core read rule is **live overlay beats latest snapshot**: if a per-email Parquet file exists under `live/` and its S3 `LastModified` is >= the latest snapshot's `LastModified`, the live file is used; otherwise the snapshot partition is filtered by email. Threat model: all compute is read-only against every upstream API; write access is AWS-internal only, and access to source credentials is scoped to the Lambda execution roles.

---

## 2. System Diagram

```mermaid
flowchart TD
    subgraph Sources["Sources (external APIs)"]
        OKTA[Okta API]
        FS[Freshservice API]
        JIRA[Jira Cloud API]
        KANDJI[Kandji API]
    end

    subgraph Compute["Compute (AWS Lambda)"]
        SYNC["user360-sync\n1024 MB · 14 min\nnightly @ 03:00 UTC"]
        REFRESH["user360-refresh-user\n512 MB · 60s\non-demand"]
    end

    subgraph Storage["Storage (S3 user360-{account_id})"]
        RAW["raw/{source}/dt=YYYY-MM-DD/all.json.gz"]
        SNAP["snapshots/dt=YYYY-MM-DD/{table}.parquet\n+ _status.json"]
        LIVE["live/{table}/{email}.parquet"]
    end

    subgraph Access["Access layer"]
        CLI["user360 CLI\n(local Python, boto3)"]
        EC2["EC2 t3.small\nCaddy + oauth2-proxy\n+ Streamlit"]
        OKTA_IDP["Okta OIDC\n(oauth2-proxy)"]
    end

    EB["EventBridge\nnightly cron"] -->|triggers| SYNC
    SM["Secrets Manager\nuser360/{okta,fs,jira,kandji}"] -->|loaded by handler| SYNC
    SM -->|loaded by handler| REFRESH
    SNS["SNS alerts\n(on Lambda error)"] -.->|alarm| SYNC

    OKTA --> SYNC
    FS   --> SYNC
    JIRA --> SYNC
    KANDJI --> SYNC

    SYNC --> RAW
    SYNC --> SNAP
    SYNC -->|wipes| LIVE

    CLI -->|lookup_user refresh=True| REFRESH
    EC2 -->|lookup_user refresh=True| REFRESH

    REFRESH --> LIVE
    OKTA --> REFRESH
    FS   --> REFRESH
    JIRA --> REFRESH
    KANDJI --> REFRESH

    SNAP -->|read via pyarrow+boto3| CLI
    LIVE -->|read via pyarrow+boto3| CLI
    SNAP -->|read via pyarrow+boto3| EC2
    LIVE -->|read via pyarrow+boto3| EC2

    OKTA_IDP -->|OIDC authn| EC2

    IAM_LAMBDA["IAM: lambda-role\n(S3 rw, SM read,\nSNS publish)"] -.-> SYNC
    IAM_LAMBDA -.-> REFRESH
    IAM_EC2["IAM: ec2-role\n(S3 ro, Lambda invoke)\nNO Secrets Manager"] -.-> EC2
    IAM_CLI["IAM: cli-policy\n(S3 ro, Lambda invoke)"] -.-> CLI
```

---

## 3. Layered Module Map

```mermaid
graph TD
    CLI["cli/*"]
    DASH["dashboard/*"]
    HAND["handlers/*"]
    SRC["sources/*"]
    SRC_BASE["sources/base.py"]
    STORE["storage/*"]

    CLI --> STORE
    DASH --> STORE
    HAND --> SRC
    HAND --> STORE
    SRC --> SRC_BASE
```

**Boundary rules (enforced by convention; violations are bugs):**

- `sources/*` — HTTP fetch + per-record transform only. Must not import `storage`, `handlers`, boto3 S3, or DuckDB. May only import `sources.base`.
- `storage/*` — S3/Parquet/DuckDB read/write only. Must not import `sources` or call source APIs.
- `handlers/*` — the only code that calls `load_secret()` from Secrets Manager. Orchestrates `sources` and `storage`. Both Lambda handlers live here.
- `cli/*` and `dashboard/*` — consume `storage.duckdb_query.lookup_user` and `storage.trends.*`. Do not call sources directly.

---

## 4. Data Flow Sequences

### Nightly sync

```mermaid
sequenceDiagram
    participant EB as EventBridge
    participant L as user360-sync Lambda
    participant SM as Secrets Manager
    participant API as Source API (×4)
    participant S3

    EB->>L: cron trigger @ 03:00 UTC
    L->>SM: load_secret("user360/{okta,fs,jira,kandji}")
    loop for each source
        L->>API: fetch_all()
        API-->>L: raw records (paginated)
        L->>S3: put raw/{source}/dt=DATE/all.json.gz
        L->>L: transform() each record
        L->>S3: write_parquet → snapshots/dt=DATE.staging/{table}.parquet
        L->>S3: copy_object → snapshots/dt=DATE/{table}.parquet
        L->>S3: delete_object staging key (in finally)
    end
    L->>S3: put snapshots/dt=DATE/_status.json (completed_at = now)
    L->>S3: delete_prefix live/ (wipe all overlays)
```

**Note:** `_resolve_manager_emails` runs after Okta fetch_all but before write_parquet for the users table. `completed_at` is stamped at the very end (not start) so staleness reporting is accurate.

### On-demand lookup

```mermaid
sequenceDiagram
    participant CALLER as CLI / Dashboard
    participant LAMBDA as user360-refresh-user
    participant SM as Secrets Manager
    participant API as Source API (×4, parallel)
    participant S3

    CALLER->>LAMBDA: invoke({"email": "x@co.com"})
    LAMBDA->>SM: load_secret × 4
    par fetch in parallel (ThreadPoolExecutor max_workers=4)
        LAMBDA->>API: fetch_one(email)
        API-->>LAMBDA: raw records
        LAMBDA->>S3: write_parquet → live/{table}/{email}.parquet
    end
    LAMBDA-->>CALLER: {ok, sources: {name: {ok, row_count, error}}, record}

    CALLER->>S3: s3_layout.latest_snapshot_date()
    loop for each table
        CALLER->>S3: head_object live/{table}/{email}.parquet
        alt live is fresher than snapshot
            CALLER->>S3: get_object live/{table}/{email}.parquet
        else
            CALLER->>S3: get_object snapshots/dt=DATE/{table}.parquet
            CALLER->>CALLER: filter rows by email column(s)
        end
    end
    Note over CALLER: users table: if live manager_email is None,<br/>fall back to snapshot's manager_email
    CALLER-->>CALLER: return merged record dict
```

---

## 5. Atomicity Story

- **Per-file (`parquet_writer`):** `write_parquet` writes to `{key}.tmp`, then `copy_object` to `{key}`, then `delete_object` tmp in a `try/finally`. A reader polling `{key}` never sees a partial file; a failed copy still cleans up the tmp.
- **Per-snapshot (`sync_all`):** each source writes to `snapshots/dt=DATE.staging/{table}.parquet`, then copies to `snapshots/dt=DATE/{table}.parquet`, then deletes the staging key in a `try/finally`. A partial run leaves staging keys, not final-partition keys.
- **Read-side (`s3_layout.latest_snapshot_date`):** filters out any partition whose `dt=` suffix ends in `.staging`. Readers can only see fully-promoted snapshots.

---

## 6. Schema Reference

### `users` — join key: `email`

| field | pyarrow type |
|---|---|
| `okta_user_id` | `string()` |
| `email` | `string()` |
| `first_name` | `string()` |
| `last_name` | `string()` |
| `status` | `string()` |
| `manager_email` | `string()` |
| `department` | `string()` |
| `title` | `string()` |
| `location` | `string()` |
| `hire_date` | `date32()` |
| `okta_groups` | `list_(string())` |
| `freshservice_requester_id` | `string()` |
| `jira_account_id` | `string()` |
| `kandji_user_id` | `string()` |
| `synced_at` | `timestamp("us", tz="UTC")` |

### `tickets` — join key: `requester_email`

| field | pyarrow type |
|---|---|
| `ticket_id` | `string()` |
| `requester_email` | `string()` |
| `subject` | `string()` |
| `status` | `string()` |
| `priority` | `string()` |
| `category` | `string()` |
| `group_name` | `string()` |
| `agent_email` | `string()` |
| `created_at` | `timestamp("us", tz="UTC")` |
| `resolved_at` | `timestamp("us", tz="UTC")` |
| `sla_breached` | `bool_()` |
| `tags` | `list_(string())` |

### `issues` — join keys: `assignee_email` OR `reporter_email` (match either)

| field | pyarrow type |
|---|---|
| `issue_key` | `string()` |
| `project_key` | `string()` |
| `project_name` | `string()` |
| `assignee_email` | `string()` |
| `reporter_email` | `string()` |
| `status` | `string()` |
| `issue_type` | `string()` |
| `priority` | `string()` |
| `created_at` | `timestamp("us", tz="UTC")` |
| `updated_at` | `timestamp("us", tz="UTC")` |
| `resolved_at` | `timestamp("us", tz="UTC")` |
| `labels` | `list_(string())` |

### `devices` — join key: `user_email`

| field | pyarrow type |
|---|---|
| `device_id` | `string()` |
| `serial_number` | `string()` |
| `user_email` | `string()` |
| `model` | `string()` |
| `os_version` | `string()` |
| `blueprint` | `string()` |
| `asset_tag` | `string()` |
| `compliance_status` | `string()` |
| `last_check_in` | `timestamp("us", tz="UTC")` |
| `enrollment_date` | `timestamp("us", tz="UTC")` |

---

## 7. Locked Signatures (Cross-File Contract)

These names are imported by multiple files and must not be renamed without updating all callers.

```python
# storage/s3_layout.py
def bucket_name(account_id: str) -> str
def snapshot_key(date: str, table: str) -> str           # "snapshots/dt={date}/{table}.parquet"
def snapshot_staging_key(date: str, table: str) -> str   # "snapshots/dt={date}.staging/{table}.parquet"
def status_key(date: str) -> str                         # "snapshots/dt={date}/_status.json"
def live_key(table: str, email: str) -> str              # "live/{table}/{email.lower()}.parquet"
def raw_key(source: str, date: str, name: str) -> str    # "raw/{source}/dt={date}/{name}.json.gz"
def latest_snapshot_date(s3, bucket: str) -> str | None  # skips .staging partitions

# storage/parquet_writer.py
def write_parquet(s3, bucket: str, key: str, rows: list[dict], schema: pa.Schema) -> int

# sources/base.py
class Source(ABC):
    source_name: str    # class attr: "okta" | "freshservice" | "jira" | "kandji"
    table_name: str     # class attr: "users" | "tickets" | "issues" | "devices"
    def __init__(self, secret: dict) -> None
    def fetch_all(self) -> Iterator[dict]: ...
    def fetch_one(self, email: str) -> Iterator[dict]: ...
    def transform(self, raw: dict) -> dict: ...

def load_secret(name: str) -> dict   # only handlers call this

# storage/duckdb_query.py
def get_con(bucket: str) -> duckdb.DuckDBPyConnection
def latest_snapshot_date(con: duckdb.DuckDBPyConnection, bucket: str) -> str | None
def lookup_user(
    email: str,
    *,
    refresh: bool,
    bucket: str,
    lambda_client=None,
) -> dict
# Returns: {"users": dict|None, "tickets": list[dict], "issues": list[dict],
#           "devices": list[dict], "snapshot_date": str|None,
#           "refreshed_at": str|None, "warnings": list[str]}

# handlers/sync_all.py
def handler(event: dict, context) -> dict
def _build_sources() -> list[Source]
def _resolve_manager_emails(user_rows: list[dict], raw_users: list[dict]) -> None

# handlers/refresh_user.py
def handler(event: dict, context) -> dict   # input: {"email": "..."}
def _build_sources() -> list[Source]
def _refresh_one_source(
    src: Source, email: str, s3, bucket: str, now: datetime
) -> tuple[str, dict, list[dict]]

# storage/trends.py
def ticket_volume_by_department(bucket: str, period_days: int = 90) -> list[dict]
def device_age_histogram(bucket: str, bucket_months: int = 6) -> list[dict]
def tickets_per_user_vs_device_age(bucket: str, period_days: int = 90) -> list[dict]
```

---

## 8. Test Architecture

- Tests mirror `src/` layout under `tests/` (e.g. `tests/handlers/test_sync_all.py`).
- AWS services mocked with moto's `mock_aws` decorator, scoped at test function or fixture level.
- HTTP clients (httpx-based sources) mocked with respx. Register specific routes (with query params) before catch-all routes — respx 0.23 is first-match-wins.
- Lambda `invoke` calls mocked via boto3/moto mock in `tests/cli/test_lookup.py` and `tests/cli/test_sync.py`.
- Streamlit pages tested via `streamlit.testing.v1.AppTest` — smoke tests only (render without exception), not full UI interaction.
- Test fixtures (JSON response payloads) under `tests/fixtures/{okta,fs,jira,kandji}/`.
- Global test setup in `tests/conftest.py` — sets fake AWS credentials and region via monkeypatch; provides `account_id` and `bucket` fixtures.
- **72 tests** as of latest commit.
