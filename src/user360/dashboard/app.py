"""user360 dashboard entrypoint. Streamlit auto-discovers `pages/`."""
import streamlit as st

st.set_page_config(page_title="user360", layout="wide")
st.title("user360")
st.write("Pick a page from the sidebar: Lookup or Status.")
