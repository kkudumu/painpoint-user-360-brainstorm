"""Reusable Streamlit components for user profile rendering."""
from __future__ import annotations

import streamlit as st


def render_profile(user: dict) -> None:
    cols = st.columns(2)
    cols[0].markdown(f"**Email** — {user['email']}")
    cols[0].markdown(f"**Name** — {user.get('first_name', '')} {user.get('last_name', '')}")
    cols[0].markdown(f"**Status** — {user.get('status', '')}")
    cols[0].markdown(f"**Manager** — {user.get('manager_email') or '-'}")
    cols[1].markdown(f"**Department** — {user.get('department') or '-'}")
    cols[1].markdown(f"**Title** — {user.get('title') or '-'}")
    cols[1].markdown(f"**Location** — {user.get('location') or '-'}")
    cols[1].markdown(f"**Groups** — {', '.join(user.get('okta_groups') or []) or '-'}")


def render_devices(devices: list[dict]) -> None:
    if not devices:
        st.info("No devices.")
        return
    st.dataframe(devices, hide_index=True, use_container_width=True)


def render_tickets(tickets: list[dict]) -> None:
    if not tickets:
        st.info("No tickets in the last 12 months.")
        return
    st.dataframe(tickets, hide_index=True, use_container_width=True)


def render_issues(issues: list[dict]) -> None:
    if not issues:
        st.info("No Jira issues.")
        return
    st.dataframe(issues, hide_index=True, use_container_width=True)
