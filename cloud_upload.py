"""Keep hosted uploads on Streamlit's existing session WebSocket."""

from base64 import b64decode
from binascii import Error
from pathlib import Path, PureWindowsPath
from uuid import uuid4

import streamlit as st


def hosted_uploads(prefix, limit_mb, max_files):
    pending = st.session_state.setdefault(f"{prefix}:pending-uploads", {})
    component = st.components.v2.component(
        "brightswipe_cloud_upload",
        html='<label for="resume-upload">Upload a résumé</label>'
        '<input id="resume-upload" type="file" accept=".pdf,.docx,.txt"><div role="status"></div>',
        css="""
        label { display: block; margin-bottom: .4rem; font-size: .9rem; }
        input { display: block; width: 100%; padding: .75rem; box-sizing: border-box;
          border: 1px solid #dce5df; border-radius: .6rem; background: white; font: inherit; }
        [role=status] { color: #435850; font-size: .85rem; margin-top: .35rem; }
        """,
        js=Path(__file__).with_name("cloud_upload.js").read_text(encoding="utf-8"),
    )
    limit_bytes = limit_mb * 1024 * 1024
    result = component(
        key=f"{prefix}:cloud-upload",
        data={"maxBytes": limit_bytes, "remaining": max_files - len(pending)},
        on_file_change=lambda: None,
    )
    data = result.get("file")
    if data is not None and len(pending) < max_files:
        try:
            name = PureWindowsPath(data["name"]).name
            encoded = data["content"]
            if len(encoded) > ((limit_bytes + 2) // 3) * 4:
                raise ValueError
            content = b64decode(encoded, validate=True)
            if Path(name).suffix.lower() not in {".pdf", ".docx", ".txt"} or not 0 < len(content) <= limit_bytes:
                raise ValueError
        except (Error, KeyError, TypeError, ValueError):
            st.error("Choose a non-empty PDF, DOCX, or TXT file within the size limit.")
        else:
            pending[uuid4().hex] = {"name": name, "content": content}
            st.rerun()

    for key, file in list(pending.items()):
        if st.button(f"Remove {file['name']}", key=f"{prefix}:remove-upload:{key}"):
            pending.pop(key)
            st.rerun()
    return pending
