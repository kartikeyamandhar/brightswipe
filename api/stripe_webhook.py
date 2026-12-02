"""Stripe events that start, change, or end a student's Pro subscription.

Point a Stripe webhook at /api/stripe_webhook for checkout.session.completed,
customer.subscription.updated, and customer.subscription.deleted. Every request must carry
a valid Stripe-Signature for STRIPE_WEBHOOK_SECRET.
"""

import json
import sys
from http.server import BaseHTTPRequestHandler
from os import environ
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import accounts  # noqa: E402
import plans  # noqa: E402

MAX_BODY = 1_000_000


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_BODY:
            return self.reply(400, "bad request")
        body = self.rfile.read(length)
        secret = environ.get("STRIPE_WEBHOOK_SECRET")
        if not secret or not plans.verify_signature(body, self.headers.get("Stripe-Signature"), secret):
            return self.reply(400, "bad signature")
        try:
            plans.record_event(json.loads(body))
        except ValueError:
            return self.reply(400, "bad json")
        except accounts.AccountError:
            return self.reply(500, "try again")  # Stripe retries failed deliveries.
        self.reply(200, "ok")

    def reply(self, status, text):
        data = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
