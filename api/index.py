"""ASGI entrypoint for Vercel's Python runtime."""

from pathlib import Path

import streamlit as st
from streamlit import config


config.set_option("global.developmentMode", False)
streamlit_app = st.App(Path(__file__).resolve().parents[1] / "app.py")


async def app(scope, receive, send):
    await streamlit_app(scope, receive, send)
