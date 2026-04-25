"""Status page — latest snapshot, per-source health, manual sync trigger."""
import json
import os
from datetime import datetime, timezone

import boto3
import streamlit as st

from user360.storage import s3_layout

st.title("Status")
bucket = os.environ["USER360_BUCKET"]
s3 = boto3.client("s3")

date = s3_layout.latest_snapshot_date(s3, bucket)
if not date:
    st.warning("No snapshots found.")
    st.stop()

body = s3.get_object(Bucket=bucket, Key=s3_layout.status_key(date))["Body"].read()
info = json.loads(body)

completed = info.get("completed_at")
if completed:
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(completed)).total_seconds() / 3600
    st.metric("Latest snapshot", date, delta=f"{age:.1f}h ago")
    if age > 36:
        st.error("Snapshot is older than 36 hours.")

st.subheader("Sources")
for name, s in info.get("sources", {}).items():
    if s.get("ok"):
        st.success(f"{name} — OK · {s.get('row_count', 0)} rows")
    else:
        st.error(f"{name} — FAIL · {s.get('error', '')}")

if st.button("Trigger sync now"):
    client = boto3.client("lambda")
    with st.spinner("Running user360-sync …"):
        resp = client.invoke(FunctionName="user360-sync", InvocationType="RequestResponse")
        payload = json.loads(resp["Payload"].read() or b"{}")
    if payload.get("ok"):
        st.success("Sync started successfully. Reload to see updated status.")
    else:
        st.error(f"Sync failed: {payload}")
