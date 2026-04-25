"""Pyarrow schemas for the four user360 tables."""
import pyarrow as pa

USERS_SCHEMA = pa.schema([
    ("okta_user_id", pa.string()),
    ("email", pa.string()),
    ("first_name", pa.string()),
    ("last_name", pa.string()),
    ("status", pa.string()),
    ("manager_email", pa.string()),
    ("department", pa.string()),
    ("title", pa.string()),
    ("location", pa.string()),
    ("hire_date", pa.date32()),
    ("okta_groups", pa.list_(pa.string())),
    ("freshservice_requester_id", pa.string()),
    ("jira_account_id", pa.string()),
    ("kandji_user_id", pa.string()),
    ("synced_at", pa.timestamp("us", tz="UTC")),
])

TICKETS_SCHEMA = pa.schema([
    ("ticket_id", pa.string()),
    ("requester_email", pa.string()),
    ("subject", pa.string()),
    ("status", pa.string()),
    ("priority", pa.string()),
    ("category", pa.string()),
    ("group_name", pa.string()),
    ("agent_email", pa.string()),
    ("created_at", pa.timestamp("us", tz="UTC")),
    ("resolved_at", pa.timestamp("us", tz="UTC")),
    ("sla_breached", pa.bool_()),
    ("tags", pa.list_(pa.string())),
])

ISSUES_SCHEMA = pa.schema([
    ("issue_key", pa.string()),
    ("project_key", pa.string()),
    ("project_name", pa.string()),
    ("assignee_email", pa.string()),
    ("reporter_email", pa.string()),
    ("status", pa.string()),
    ("issue_type", pa.string()),
    ("priority", pa.string()),
    ("created_at", pa.timestamp("us", tz="UTC")),
    ("updated_at", pa.timestamp("us", tz="UTC")),
    ("resolved_at", pa.timestamp("us", tz="UTC")),
    ("labels", pa.list_(pa.string())),
])

DEVICES_SCHEMA = pa.schema([
    ("device_id", pa.string()),
    ("serial_number", pa.string()),
    ("user_email", pa.string()),
    ("model", pa.string()),
    ("os_version", pa.string()),
    ("blueprint", pa.string()),
    ("asset_tag", pa.string()),
    ("compliance_status", pa.string()),
    ("last_check_in", pa.timestamp("us", tz="UTC")),
    ("enrollment_date", pa.timestamp("us", tz="UTC")),
])

SCHEMA_BY_TABLE = {
    "users": USERS_SCHEMA,
    "tickets": TICKETS_SCHEMA,
    "issues": ISSUES_SCHEMA,
    "devices": DEVICES_SCHEMA,
}
