# MEMORY.md — AI Agent Entry Point for user360

> Read this first. It is the single entry point for picking up this codebase. After this, read `ARCHITECTURE.md` for diagrams and signatures.

---

## Quick Orientation

- **What it does:** Joins Okta, Freshservice, Jira, and Kandji on email into a per-user 360-degree view. Exposed via a Click CLI and a Streamlit dashboard. Nightly Lambda sync + on-demand single-user refresh Lambda.
- **What's done (Phase 1 + 2):** All four sources, both Lambda handlers, S3/Parquet/DuckDB read layer, CLI (status/lookup/sync/trends), Streamlit dashboard (Lookup/Trends/Status pages), infra scripts (Lambda + EC2). 72 tests passing.
- **What's not done:** No writes back to any source. No real-time event stream. No customer-facing access. Phase 2 trends are present in code but were explicitly out of scope for the original implementation plan — they shipped anyway.
- **Where to read first:** This file → `ARCHITECTURE.md` → then the specific module you're touching. The original spec is at `docs/superpowers/specs/2026-04-25-user360-design.md`.

---

## How to Navigate

| Task | Files to read |
|---|---|
| Add a new source | `sources/base.py` + `sources/okta.py` (model) + `handlers/sync_all.py` + `handlers/refresh_user.py` |
| Add a new trend | `storage/trends.py` + `cli/trends.py` + `dashboard/pages/2_Trends.py` |
| Change schemas | `storage/schemas.py` — **any change ripples through**: all four `sources/*.transform()`, `duckdb_query._EMAIL_COLS` map, and `storage/trends.py` field accesses |
| Fix a sync bug | `handlers/sync_all.py` + `tests/handlers/test_sync_all.py` |
| Fix a lookup/merge bug | `storage/duckdb_query.py` + `tests/storage/test_duckdb_query.py` |
| Fix a source fetch bug | `sources/{okta,freshservice,jira,kandji}.py` + `tests/sources/test_*.py` |
| Add a CLI command | `cli/` + register in `cli/main.py` + `pyproject.toml [project.scripts]` |
| Change infra / Lambda env vars | `infra/lambda/provision.sh` `--environment` flags |
| Change EC2 setup | `infra/ec2/deploy.sh`, `Caddyfile`, `streamlit.service`, `oauth2-proxy.cfg.tmpl` |

---

## Architecture Decisions (ADRs)

**1. Read-only against all sources**
Status: Decided. Context: IT team wanted a unified view without risk of accidental writes. Decision: system issues only GET requests; no POST/PUT/DELETE to Okta, FS, Jira, or Kandji. Consequences: safe to run in production; no rollback needed for bugs; can't fix upstream data from this system.

**2. Email as the join key**
Status: Decided. Context: SCIM provisioning keeps email consistent across all four systems. Decision: email lowercased at ingest in every `transform()` and in `s3_layout.live_key()`. Consequences: join is a string equality check; no UUID mapping table needed; case bugs at ingest silently break lookups.

**3. Daily batch + on-demand single-user refresh**
Status: Decided. Context: user explicitly chose this in the brainstorm (over pure batch or pure real-time). Decision: `user360-sync` runs nightly via EventBridge cron; `user360-refresh-user` is invoked on lookup with `refresh=True`. Consequences: staleness up to 24h for passive views; on-demand refresh gives fresh data when needed without rebuilding the snapshot.

**4. AWS Lambda for compute (not GitHub Actions)**
Status: Decided. Context: user pivoted during brainstorm Q4c — GH Actions would require managing secrets in GH and has a 6h job limit. Decision: two Lambdas with specific IAM roles. Consequences: Lambda layer must be built on linux/amd64 Docker; 15-min max execution time is tight but sufficient (14-min observed sync).

**5. S3 + Parquet + DuckDB**
Status: Decided. Context: needed cheap storage that also enables trend queries over time without a DB migration. Decision: Parquet on S3, DuckDB for reads. Consequences: trends queries are "free" because every snapshot is a daily partition row; DuckDB httpfs bypasses moto (see ADR 6).

**6. pyarrow + boto3 for reads (not DuckDB httpfs)**
Status: Decided. Context: DuckDB's httpfs extension issues raw HTTP requests to the S3 endpoint, bypassing moto's boto-layer interception in tests. Tests would hit real AWS. Decision: all parquet reads use `pq.read_table(io.BytesIO(s3.get_object(...)["Body"].read()))`. `get_con()` still returns a DuckDB connection for API stability. Consequences: test/prod parity guaranteed; pyarrow read performance is adequate at current scale (~2k users); re-evaluate when trends scan 365 partitions and become slow.

**7. Atomic snapshot promotion via .staging key**
Status: Decided. Context: a Lambda timeout mid-sync would leave readers with partial data. Decision: write to `snapshots/dt=DATE.staging/{table}.parquet`, copy to `snapshots/dt=DATE/{table}.parquet`, delete staging in `finally`. `latest_snapshot_date()` skips any partition ending in `.staging`. Consequences: readers never see in-flight snapshots; failed syncs leave no staging debris.

**8. Manager email resolved post-hoc by handler, not by Okta source**
Status: Decided. Context: Okta's `profile.managerId` is a user ID, not an email. Resolving it requires looking up the manager in the same user list — sources can't see sibling rows. Decision: `sync_all._resolve_manager_emails()` runs after `fetch_all()` returns all users, patches `user_rows` in place. Consequences: `OktaSource.transform()` always sets `manager_email=None`; the handler patches it before `write_parquet`. Do not resolve in the source.

**9. Manager email fallback in duckdb_query for refresh path**
Status: Decided. Context: `refresh_user` fetches one user via `fetch_one(email)` — it has no peer rows, so it can't resolve `managerId` without a second API call. Decision: `_read_table_for_email` checks if the live overlay has `manager_email=None` for the users table; if so, reads the snapshot's value and patches the live row before returning. Consequences: manager_email is never silently wiped by a refresh; stale manager info is preferred over None.

**10. Issues snapshot read matches both assignee_email AND reporter_email**
Status: Decided. Context: `JiraSource.fetch_one()` queries `(assignee = X OR reporter = X)`, so a user may appear in either column. Decision: `duckdb_query._EMAIL_COLS["issues"] = ("assignee_email", "reporter_email")`; filtering checks both. Consequences: snapshot and live reads are symmetric; adding a third Jira email column requires updating `_EMAIL_COLS` and `JiraSource.fetch_one()`.

**11. Streamlit on long-running EC2 (not Cloud Run / Fargate)**
Status: Decided. Context: user already has a t3.small; Caddy + oauth2-proxy is a known, well-documented pattern. Decision: Streamlit runs as a systemd service on Amazon Linux 2023; Caddy terminates TLS; oauth2-proxy enforces Okta OIDC. Consequences: no cold-start latency; manual patching required; instance profile explicitly excludes Secrets Manager (defense in depth).

**12. Click for CLI**
Status: Decided. Context: standard Python CLI framework; `entry_points` in pyproject.toml installs the `user360` command; `click.testing.CliRunner` is excellent for unit tests. Decision: all CLI commands use Click decorators. Consequences: consistent help text; easy testing without subprocess; subcommand groups (`trends`) are first-class.

**13. Plain shell + AWS CLI for provisioning (not CloudFormation/Terraform)**
Status: Decided. Context: at this team size and scope, IaC tooling costs more in reading/state management than it saves. Decision: `infra/lambda/provision.sh` and `infra/ec2/deploy.sh` are idempotent shell scripts using AWS CLI. Consequences: easy to read and audit; no state file drift; manual to extend.

**14. EC2 instance profile excludes Secrets Manager**
Status: Decided. Context: defense in depth — the dashboard never needs source API tokens (Okta, FS, Jira, Kandji). Only Lambda roles need SM access. Decision: `infra/lambda/policies/ec2-role-permissions.json` grants S3 read + Lambda invoke only. Consequences: a compromised EC2 instance cannot exfiltrate source API credentials.

**15. SCHEMA_BY_TABLE lookup dict**
Status: Decided. Context: handlers iterate sources by `source.table_name`; an explicit dict keeps the coupling between table names and schemas visible and compiler-checkable. Decision: `storage/schemas.py` exports `SCHEMA_BY_TABLE = {"users": ..., "tickets": ..., ...}`. Consequences: adding a new table requires updating this dict; missing entry raises KeyError at handler start (fast failure).

**16. Per-source try/except in sync_all**
Status: Decided. Context: a failing Freshservice API must not prevent Okta, Jira, and Kandji from syncing. Decision: each source in `sync_all.handler` is wrapped in its own `try/except`; failures are recorded in `_status.json` with `ok=False` and `error` message. Consequences: partial sync is preferred over total failure; status page shows exactly which sources failed.

**17. Freshservice status code 2 = "Open"**
Status: Decided (with a bug history). Context: FS API returns integer status codes. The mapping was briefly inverted during development. Decision: `_STATUS = {2: "Open", 3: "Pending", 4: "Resolved", 5: "Closed"}` in `sources/freshservice.py`. Consequences: if FS changes their codes, update this dict; the schema field is a free-form string, so no migration needed.

**18. completed_at recorded at end of sync_all, not start**
Status: Decided. Context: a 14-minute sync stamped at start would show `completed_at` as 14 minutes stale before the run even finishes, causing false staleness alerts. Decision: `status["completed_at"] = datetime.now(timezone.utc).isoformat()` is set after all sources complete. Consequences: staleness clock is accurate; the status JSON is written as the very last S3 put.

**19. Ruff with F401 enforced**
Status: Decided. Context: catches vestigial imports during rapid refactor cycles where modules are renamed or inlined. Decision: `ruff` is in `[dev]` dependencies; F401 (unused imports) is enforced. Consequences: `make lint` fails on unused imports; useful for catching refactor leftovers early.

**20. Phase 2 trends in same repo, same data store**
Status: Decided. Context: design spec section 15 explicitly states "trends queries are essentially free because every snapshot is a daily row." Decision: `storage/trends.py`, `cli/trends.py`, and `dashboard/pages/2_Trends.py` are in the same package; they read the same S3 bucket via pyarrow. Consequences: no new infrastructure; trends add zero marginal cost to the nightly sync; all aggregation is in-memory pyarrow over the latest snapshot (not 365-partition scans — see individual function docstrings).

---

## Gotchas — Don't Get Burned

- **moto + Streamlit testing:** `moto.mock_aws` does NOT reliably intercept httpx-based clients inside `streamlit.testing.v1.AppTest`. Use boto3 for all AWS calls inside Streamlit pages; never add direct httpx calls to dashboard code.
- **respx route ordering:** respx 0.23 is first-match-wins. Register routes with specific query params before catch-all routes, or the catch-all swallows parameterized requests.
- **DuckDB connection vs actual reads:** `get_con()` returns a real DuckDB connection but it is not used for any reads in Phase 1. All reads use pyarrow + boto3. The connection exists for API stability and future Phase 2 DuckDB SQL work. Do not add httpfs-based reads without also fixing the moto test-parity problem.
- **Okta fetch_one accepts email as user ID:** `/api/v1/users/{email}` works because Okta's user lookup endpoint accepts both user IDs and login emails. Don't assume it only accepts one format.
- **Lambda layer must be built on linux/amd64:** `infra/lambda/lambda-layer/build.sh` uses Docker to build on `linux/amd64`. Building natively on macOS arm64 produces a broken layer that will fail at Lambda cold start.
- **`_resolve_manager_emails` mutates in place:** it patches `user_rows[*]["manager_email"]` in place. The same list object is passed to `write_parquet` immediately after. Do not introduce an intermediate copy — the patch will be lost.
- **Date strings are intentionally strings:** `snapshot_key("2026-04-25", "users")` and comparisons like `d >= since.isoformat()` in `_list_snapshot_dates` rely on ISO 8601 lexicographic ordering. Do not convert to `datetime.date` for comparison; string comparison is correct and intentional.
- **`synced_at` field only on users table:** `sync_all.handler` stamps `synced_at = now` only if `"synced_at" in row`. Tickets, issues, and devices schemas don't have `synced_at` — `write_parquet` would reject the column. Don't add `synced_at` to other transform methods without adding it to the schema first.
- **`live/` is wiped at end of every nightly sync:** `sync_all.handler` calls `_delete_prefix(s3, bucket, "live/")` as its last step. Live overlays are intentionally ephemeral — they are only valid within the same day.

---

## Where to Look for X

| What | Where |
|---|---|
| AWS provisioning | `infra/lambda/provision.sh` |
| CLI entry point | `pyproject.toml` `[project.scripts]` → `user360.cli.main:cli` |
| Email canonicalization | every `sources/*.transform()` + `s3_layout.live_key()` (`.lower()`) |
| Lambda env vars | `infra/lambda/provision.sh` `--environment` flags (`USER360_BUCKET`, etc.) |
| Live overlay precedence rule | `storage/duckdb_query.py::_live_is_fresher_than_snapshot` |
| Manager email resolution | `handlers/sync_all.py::_resolve_manager_emails` (sync path) + `storage/duckdb_query.py::_read_table_for_email` fallback block (refresh path) |
| Schema definitions | `storage/schemas.py` |
| Status JSON shape | `handlers/sync_all.py` (writes `{"date", "sources", "completed_at"}`) · `cli/status.py` (reads) · `dashboard/pages/3_Status.py` (reads) |
| Test fixtures | `tests/fixtures/{okta,fs,jira,kandji}/` |
| Trends aggregation logic | `storage/trends.py` (pyarrow, not SQL) |
| EC2 Okta OIDC config | `infra/ec2/oauth2-proxy.cfg.tmpl` + `infra/ec2/oauth2-proxy.env.example` |
| IAM policies | `infra/lambda/policies/` (lambda-role, ec2-role, cli-policy) |

---

## Pointers

- Human-facing operator README: `README.md`
- Original design spec: `docs/superpowers/specs/2026-04-25-user360-design.md`
- Implementation plan (the spec we built against): `docs/superpowers/plans/2026-04-25-user360.md`
- System architecture diagrams and locked signatures: `ARCHITECTURE.md` (this repo)
- Auto-generated module diagram (ftm-diagram tool — do not edit): `ARCHITECTURE.mmd`, `src/DIAGRAM.mmd`, `tests/DIAGRAM.mmd`
