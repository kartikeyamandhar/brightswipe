"""Scheduled jobs, called by Vercel Cron every 30 minutes (see vercel.json).

Vercel sends `Authorization: Bearer $CRON_SECRET`; anything else is refused.
"""

import hmac
import json
import sys
from http.server import BaseHTTPRequestHandler
from os import environ
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scheduled  # noqa: E402


def authorized(header):
    secret = environ.get("CRON_SECRET")
    return bool(secret) and hmac.compare_digest((header or "").encode(), f"Bearer {secret}".encode())


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if not authorized(self.headers.get("Authorization")):
            return self.reply(401, {"error": "unauthorized"})
        self.reply(200, scheduled.run())

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
