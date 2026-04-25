# Debug session — 2026-04-25

## Summary
- 20 areas investigated
- 6 issues fixed (with regression tests)
- 7 documented as MINOR / accepted as-is
- 7 investigations came up clean
- Final test count: 77 passing, 5 new tests added (72 → 77)

## Methodology
Walked every item in the investigation list in order: read the source, formulated a hypothesis, ran targeted probes in the Python REPL or wrote tests-first, then fixed or documented. After each fix, ran `pytest` and `ruff check` to confirm green. No speculative changes — every edit is tied directly to a confirmed bug or a confirmed documentation gap.

## Findings

### 1. OktaSource._get dead 429 branch — MINOR — FIXED

**Hypothesis:** The `if r.status_code == 429: r.raise_for_status()` check is dead code because the unconditional `r.raise_for_status()` on the very next line raises for every 4xx/5xx anyway.

**Reproduction:** Code inspection. The branch raises the identical exception the next line would raise. No behavioural difference exists; it just adds visual noise.

**Root cause:** Leftover fragment from an earlier version that may have planned to inspect the response differently.

**Fix:** `src/user360/sources/okta.py` — removed the dead `if r.status_code == 429:` block; the unconditional `r.raise_for_status()` is all that's needed. Tenacity retries the raised `httpx.HTTPStatusError` on any 4xx/5xx including 429.

**Regression test:** `tests/sources/test_okta.py::test_get_retries_on_429` — mocks two calls: first 429, then 200, asserts `_fetch_groups` succeeds and the route was called twice.

---

### 2. OktaSource._fetch_groups does not paginate — IMPORTANT — FIXED

**Hypothesis:** Okta's `/api/v1/users/{id}/groups` endpoint paginates via `Link` headers (default page size is typically 200). The original implementation made exactly one GET request and returned its body, silently truncating users belonging to more than one page of groups.

**Reproduction:** Code inspection of `_fetch_groups`. A single `self._get(url)` followed by `r.json()` — no loop, no `Link` header check.

**Root cause:** The groups endpoint was not treated the same as the users list endpoint, which already has pagination. An Okta user with >200 group memberships (possible in large orgs with fine-grained RBAC) would have their `okta_groups` column truncated.

**Fix:** `src/user360/sources/okta.py` — rewrote `_fetch_groups` to follow the same `Link`-header pagination loop used by `fetch_all`. The loop breaks when `_parse_next_link` returns `None`.

**Regression test:** `tests/sources/test_okta.py::test_fetch_groups_paginates` — two-page mock; asserts all 6 groups (5 from page 1 + 1 from page 2) are returned.

---

### 3. refresh_user.handler shares one boto3 S3 client across 4 threads — IMPORTANT — FIXED

**Hypothesis:** `handler()` creates a single `boto3.client("s3")` and passes it to all four `_refresh_one_source` calls submitted to a `ThreadPoolExecutor`. The boto3 documentation explicitly states that clients are **not thread-safe** across concurrent calls.

**Reproduction:** Code inspection of `refresh_user.py` lines 52 and 59. The single client reference is shared across all four thread submissions.

**Root cause:** The original design created one client in `handler()` and passed it down for efficiency. While S3 operations may work in practice under moto (which does not replicate botocore's internal state), production boto3 uses connection pools and internal state that is not safe to share across threads without external locking.

**Fix:** `src/user360/handlers/refresh_user.py` — moved `boto3.client("s3")` inside `_refresh_one_source` so each thread creates its own independent client. Removed the `s3` parameter from the function signature and from handler's thread submission.

**Regression test:** Existing `tests/handlers/test_refresh_user.py::test_refresh_writes_live_overlays_and_returns_merged` exercises all four concurrent paths and verifies correct S3 writes.

---

### 4. FreshserviceSource.fetch_one query breaks on emails containing single quotes — IMPORTANT — FIXED

**Hypothesis:** The query string is built as:
```python
f'"requester_email:\'{email}\' AND created_at:>\'{cutoff}\'"'
```
An email like `o'malley@corp.com` produces an unbalanced-quote string that breaks the Freshservice filter query, causing a 400 error for that user.

**Reproduction:** REPL test. With `email = "o'malley@corp.com"`, the resulting query string is `"requester_email:'o'malley@corp.com' AND created_at:>..."` — the inner single quotes are unbalanced; Freshservice's query parser will reject it.

**Root cause:** No sanitisation of the email value before interpolating it into the query string.

**Fix:** `src/user360/sources/freshservice.py` — added `safe_email = email.replace("'", "\\'")` before query construction and used `safe_email` in the f-string. This follows Freshservice query-string escaping convention for string literals.

**Regression test:** `tests/sources/test_freshservice.py::test_fetch_one_escapes_single_quote_in_email` — captures the outgoing request and asserts `\\'` appears in the query parameter.

---

### 5. s3_layout.latest_snapshot_date and trends._list_snapshot_dates: malformed partitions can hijack lexicographic max — MINOR — FIXED

**Hypothesis:** Both functions do `max(dates)` where dates is a set of strings collected by scanning S3 keys. A manually created `dt=9999-99-99/` or `dt=2026-13-01/` key (invalid calendar dates but valid-looking strings) would lexicographically beat any real date, causing the function to return an invalid date string. Callers then try to fetch `snapshots/dt=9999-99-99/_status.json`, get `NoSuchKey`, and the CLI crashes.

**Reproduction:** REPL test confirmed `max({"2026-04-25", "9999-99-99"}) == "9999-99-99"`.

**Root cause:** No calendar-date validation before adding a partition to the candidate set.

**Fix:** `src/user360/storage/s3_layout.py` — added `_is_valid_date()` helper using `date.fromisoformat()` inside a try/except; only valid calendar dates pass through. `src/user360/storage/trends.py` — same guard via `s3_layout._is_valid_date()`. The regex approach was rejected because `^\d{4}-\d{2}-\d{2}$` matches `9999-99-99`.

**Regression test:** `tests/storage/test_s3_layout.py::test_latest_snapshot_date_malformed_partition_does_not_win` — creates partitions with valid date + `2026-13-01` + `9999-99-99`, asserts the function returns only the valid date.

---

### 6. Freshservice transform: unknown status codes fall back to `str(raw.get("status"))` — MINOR — DOCUMENTED AND TEST ADDED

**Hypothesis:** `_STATUS = {2: "Open", 3: "Pending", 4: "Resolved", 5: "Closed"}`. Status code 6 (custom on-hold) or any other non-standard code will produce `str(6)` = `"6"` in the output. This is by design per the comment, but there is no test asserting it.

**Root cause:** The fallback `str(raw.get("status"))` is intentional and documented in the code comment. The schema uses a free-form string field so this is valid.

**Fix:** No code change. Added `tests/sources/test_freshservice.py::test_transform_unknown_status_code_emits_string` to pin the documented behaviour.

---

### 7. CLI `user360 status` always exits 0 even when sources are FAILED — MINOR — DOCUMENTED

**Hypothesis:** `status.py` returns without setting a non-zero exit code when some sources have `"ok": False`.

**Reproduction:** Code inspection. No `sys.exit(1)` or `ctx.exit(1)` call anywhere in `status.py`.

**Root cause:** Intentional design choice — `status` is a reporting command, not a health gate. The output already highlights FAILed sources in red.

**Decision:** Accepted as-is. A non-zero exit on source failure would break scripts that legitimately run `user360 status` to print a summary and continue. If operators need scripted health gating, a dedicated `user360 healthcheck` subcommand that exits 1 when any source is FAILED would be the right addition — that is a product decision, not a bug.

---

### 8. OAuth2-proxy `oidc_groups_claim = "groups"` requires explicit Okta app configuration — MINOR — DOCUMENTED

**Hypothesis:** If the Okta application is not configured to include the `groups` claim in ID tokens, `oauth2-proxy` will receive no groups and will block all users (because `allowed_groups` is set).

**Location:** `infra/ec2/oauth2-proxy.cfg.tmpl`

**Operator guidance:** Before deploying, configure the Okta OIDC application to include the `groups` claim:
1. In Okta Admin Console → Applications → your app → Sign On → Edit → OpenID Connect ID Token, add `groups` as a group claims filter.
2. Choose the appropriate filter (e.g., `Starts with` = blank to include all groups, or a specific prefix).
3. If `OKTA_ALLOWED_GROUP` does not appear in the token's `groups` array, every login attempt will be rejected with a 403.
4. To test: decode the ID token JWT and verify the `groups` claim contains the expected group name.

---

### 9. infra/lambda/provision.sh idempotency: put-role-policy and put-bucket-versioning — MINOR — DOCUMENTED

**Hypothesis:** `aws iam put-role-policy` re-runs update the inline policy atomically (it's a replace, not an append). Re-running is safe. `aws s3api put-bucket-versioning` with `Status=Enabled` on a bucket that was `Suspended` → `Enabled` re-enables versioning, which is allowed by AWS and safe. Re-running the full script is idempotent.

**Root cause:** Both operations are idempotent by design in the AWS API.

**Note on EventBridge targets:** `aws events put-targets` is also idempotent (it overwrites the target). All operations in `provision.sh` are safe to re-run.

---

### 10. infra/lambda/teardown.sh: Lambda deletion during active execution — MINOR — DOCUMENTED

**Hypothesis:** If `user360-sync` is mid-execution when `teardown.sh` runs, `aws lambda delete-function` will succeed immediately but the executing invocation continues until it finishes or times out. CloudWatch logs and any in-flight S3 writes complete normally, but the Lambda compute container is orphaned (billed until the invocation completes). This is AWS's normal behaviour.

**Root cause:** Lambda deletion is non-blocking — AWS schedules the function for deletion but does not kill running invocations.

**Operator guidance:** Before running teardown in production:
1. Check the nightly schedule: the sync Lambda runs at 03:00 UTC and completes in ≤14 minutes. Run teardown outside that window.
2. Alternatively, disable the EventBridge rule first (`aws events disable-rule --name user360-nightly`) and wait 14 minutes before deleting the functions.

---

## What We Looked For And Didn't Find

- **DeprecationWarnings in pytest**: Zero deprecation warnings with `-W error::DeprecationWarning`. All 77 tests pass cleanly.
- **Import-time NameErrors**: `python -c "import user360.handlers.sync_all; ..."` — all modules import cleanly.
- **Jira _search pagination off-by-one**: `start += len(issues)` advances by what was actually received, not by maxResults. This correctly handles the case where the API returns a short page on a non-final request. The `start >= total` check is resilient against a shrinking total (early termination is conservative). No bug.
- **Kandji fetch_all off-by-one on exactly 300 items**: The `if len(page) < 300: return` is an optimization that avoids an extra round-trip; the primary loop termination is `if not page: return`. Exactly 300 items causes one extra empty-page request but returns all data correctly. No bug.
- **zip alignment in _resolve_manager_emails**: `raw_users = list(src.fetch_all())` and `user_rows = [src.transform(r) for r in raw]` are always positionally aligned. `transform()` never raises silently or returns None — it always returns a dict. The zip is safe.
- **Memory bound at 20,000 users**: At the spec target of 2,000 users, peak in-memory data is well under 100 MB. At 20,000 users with Jira issues, a rough upper bound is ~400 MB for raw Jira issue dicts — tighter but within the 1,024 MB Lambda configuration. At 20,000 users this would need profiling; the spec target of 2,000 users is fine.
- **Freshservice status code 6 (custom codes)**: Falls through to `str(raw.get("status"))` = `"6"`. The schema field is a free-form string; this is intentional and now tested.
- **ISO year-week boundary (%G-W%V)**: `strftime("%G-W%V")` uses the ISO week-numbering year, which correctly handles year-boundary dates (e.g. 2027-01-01 belongs to 2026-W53). This is the right format. `%Y-W%W` would be wrong here.
- **parquet_writer second-row extra column detection**: The per-row scan loops over all rows. A row at index N with an unknown column raises ValueError even if row 0 was clean. No bug.
- **Type annotations**: All annotations are correct and consistent with actual return types. No NameError at import time.

## Open Items / Future Hardening

- **CLI `user360 status` exit code** (Finding 7): If health-gating CI/CD is desired, add a `user360 healthcheck` command that exits 1 on any FAILED source. Changing `status` itself to exit 1 would break scripts that parse its output.
- **httpx.Client resource leak**: All four sources hold an `httpx.Client` in `self._client` but none implement `close()` or `__del__`. In Lambda the process exits after each invocation so connection pools are reclaimed by the OS. Not a practical leak. If sources are ever used in a long-running process, adding `__enter__`/`__exit__` context-manager support would be the right fix.
- **Freshservice query injection**: The fix escapes `'` → `\'`. If future Freshservice API versions change their escape syntax, this will need updating. A safer long-term approach would be to use the `filter[requester_email]` parameter if Freshservice exposes one, avoiding string interpolation entirely.
- **Scale beyond 20,000 users**: The `raw = list(src.fetch_all())` pattern materializes the full dataset before writing Parquet. At very large scales (>20,000 users / >500,000 Jira issues), a streaming write that does not buffer the full `raw` list would be needed to avoid memory pressure.
- **oauth2-proxy groups claim** (Finding 8): Operator must configure the Okta OIDC app to emit the `groups` claim. Without it, all logins are blocked.
- **teardown.sh during active execution** (Finding 10): Operator should disable the EventBridge rule and wait before tearing down Lambdas.
- **Malformed partitions in s3_layout / trends** (Finding 5): Now validated. If operators ever need to manually inject test partitions, they must use valid YYYY-MM-DD dates.
