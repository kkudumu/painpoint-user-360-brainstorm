"""Trends page — fleet-wide and team-level views over the snapshot history."""
import io
import os

import streamlit as st

from user360.storage import trends as t

st.title("Trends")
bucket = os.environ["USER360_BUCKET"]


def _csv_button(label: str, rows: list[dict], filename: str) -> None:
    if not rows:
        return
    cols = list(rows[0].keys())
    buf = io.StringIO()
    buf.write(",".join(cols) + "\n")
    for r in rows:
        buf.write(",".join(str(r.get(c, "") if r.get(c) is not None else "") for c in cols) + "\n")
    st.download_button(label, buf.getvalue(), file_name=filename, mime="text/csv")


tab_volume, tab_age, tab_corr = st.tabs(["Ticket volume", "Device age", "Correlation"])

with tab_volume:
    period = st.slider("Lookback (days)", min_value=7, max_value=365, value=90, step=7, key="vol_period")
    rows = t.ticket_volume_by_department(bucket, period_days=period)
    if not rows:
        st.info("No ticket data in the latest snapshot.")
    else:
        # Pivot into a chart-friendly table: rows=week, columns=department
        weeks = sorted({r["week"] for r in rows})
        depts = sorted({r["department"] for r in rows})
        chart_data = {d: [0] * len(weeks) for d in depts}
        week_index = {w: i for i, w in enumerate(weeks)}
        for r in rows:
            chart_data[r["department"]][week_index[r["week"]]] = r["count"]
        st.bar_chart(chart_data, x_label="Week", y_label="Tickets")
        st.dataframe(rows, hide_index=True, use_container_width=True)
        _csv_button("Download CSV", rows, "ticket_volume.csv")

with tab_age:
    width = st.slider("Bucket width (months)", min_value=1, max_value=24, value=6, key="age_width")
    rows = t.device_age_histogram(bucket, bucket_months=width)
    if not rows:
        st.info("No device data.")
    else:
        st.bar_chart({r["bucket"]: r["count"] for r in rows}, x_label="Age bucket", y_label="Devices")
        st.dataframe(rows, hide_index=True, use_container_width=True)
        _csv_button("Download CSV", rows, "device_age.csv")

with tab_corr:
    period_c = st.slider("Lookback (days)", min_value=7, max_value=365, value=90, step=7, key="corr_period")
    rows = t.tickets_per_user_vs_device_age(bucket, period_days=period_c)
    if not rows:
        st.info("No correlation data — need both tickets and devices.")
    else:
        # Filter to rows with a known device age for the scatter
        plottable = [r for r in rows if r["device_age_months"] is not None]
        if plottable:
            scatter_data = {
                "device_age_months": [r["device_age_months"] for r in plottable],
                "tickets": [r["tickets"] for r in plottable],
            }
            st.scatter_chart(scatter_data, x="device_age_months", y="tickets")
        st.dataframe(rows, hide_index=True, use_container_width=True)
        _csv_button("Download CSV", rows, "correlate.csv")
