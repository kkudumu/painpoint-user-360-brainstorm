"""Lookup page — search a user, see profile + devices + tickets + projects."""
import os

import streamlit as st

from user360.dashboard.components.profile import render_devices, render_issues, render_profile, render_tickets
from user360.storage.duckdb_query import lookup_user

st.title("Lookup")
email = st.text_input("Search by email", placeholder="person@example.com")
refresh = st.checkbox("Refresh on-demand (calls Lambda)", value=True)

if not email:
    st.markdown("Search for a user by their work email to see Profile, Devices, Tickets, Projects.")
    st.stop()

bucket = os.environ["USER360_BUCKET"]
record = lookup_user(email, refresh=refresh, bucket=bucket)

if record["users"] is None:
    st.warning(f"User '{email}' not found in the latest snapshot.")
    st.stop()

for w in record.get("warnings", []):
    st.warning(w)

snap = record.get("snapshot_date")
refreshed = record.get("refreshed_at")
foot = f"Snapshot {snap}" + (f" · refreshed at {refreshed}" if refreshed else "")
st.caption(foot)

tabs = st.tabs(["Profile", "Devices", "Tickets", "Projects"])
with tabs[0]:
    render_profile(record["users"])
with tabs[1]:
    render_devices(record["devices"])
with tabs[2]:
    render_tickets(record["tickets"])
with tabs[3]:
    render_issues(record["issues"])
