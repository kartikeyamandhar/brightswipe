"""Where a student's workspace and applications live.

SupabaseStore keeps them across visits. DemoStore holds them in the browser session
so the prototype can be tried without an account. Both expose the same methods.
"""

import secrets
from base64 import b64decode, b64encode
from datetime import datetime, timezone
from uuid import uuid4

import accounts

APPLICATIONS = "/rest/v1/brightswipe_applications"
WORKSPACES = "/rest/v1/brightswipe_workspaces"
RESUMES = "/rest/v1/brightswipe_resumes"
USAGE = "/rest/v1/brightswipe_usage"
SUBSCRIPTIONS = "/rest/v1/brightswipe_subscriptions"
CODES = "/rest/v1/brightswipe_referral_codes"
REFERRALS = "/rest/v1/brightswipe_referrals"
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
WORKSPACE_KEYS = ("profile", "drafts", "skipped", "employer_accounts")
EDITABLE = {"tracking_status", "confirmed_at", "feedback", "feedback_note"}


def new_code():
    return "".join(secrets.choice(CODE_LETTERS) for _ in range(8))


def referral_counts(rows, user_id):
    return {
        "invited": sum(1 for row in rows if row["referrer_id"] == user_id),
        "completed": sum(1 for row in rows if row.get("completed_at")),
    }


def empty_workspace():
    return {"profile": None, "drafts": {}, "skipped": [], "employer_accounts": {}}


def application_row(account, employer_name, draft, details):
    if draft["email"].casefold() != account["email"].casefold():
        raise accounts.AccountError(403)
    return {
        "user_id": account["id"], "job_id": draft["job_id"], "employer_name": employer_name,
        "job_title": draft["job_title"], "started_at": draft["started_at"],
        "behavior_version": draft["behavior_version"], **details,
    }


class SupabaseStore:
    revision = None

    def __init__(self, account):
        self.account = account

    @property
    def _mine(self):
        return {"user_id": f"eq.{self.account['id']}"}

    def load_workspace(self):
        rows = accounts.supabase(
            "GET", WORKSPACES, account=self.account,
            params={**self._mine, "select": ",".join((*WORKSPACE_KEYS, "revision")), "limit": "1"},
        )
        self.revision = rows[0].pop("revision", None) if rows else None
        workspace = {**empty_workspace(), **(rows[0] if rows else {})}
        if workspace["profile"]:
            files = accounts.supabase(
                "GET", RESUMES, account=self.account,
                params={**self._mine, "select": "id,file_name,label,sha256,content,lines", "order": "position.asc"},
            )
            workspace["profile"]["resumes"] = [
                {
                    "id": row["id"], "name": row["file_name"], "label": row["label"], "sha256": row["sha256"],
                    "lines": row["lines"], "content": b64decode(row["content"]),
                }
                for row in files
            ]
        return workspace

    def save_workspace(self, workspace, revision):
        """Save only if nobody else saved since `revision` was loaded. Returns the new revision.

        Raises accounts.Conflict when another tab or device saved first, so neither save is lost silently.
        """
        profile = workspace["profile"]
        stored = {key: workspace[key] for key in WORKSPACE_KEYS}
        if profile:
            stored["profile"] = {key: value for key, value in profile.items() if key != "resumes"}
        row = {**stored, "updated_at": datetime.now(timezone.utc).isoformat()}
        if revision is None:
            rows = accounts.supabase(
                "POST", WORKSPACES, server=True, params={"on_conflict": "user_id"},
                headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
                json={"user_id": self.account["id"], **row, "revision": 1},
            )
        else:
            rows = accounts.supabase(
                "PATCH", WORKSPACES, server=True, params={**self._mine, "revision": f"eq.{revision}"},
                headers={"Prefer": "return=representation"}, json={**row, "revision": revision + 1},
            )
        if not rows:
            raise accounts.Conflict()
        return rows[0]["revision"]

    def save_resumes(self, resumes, before):
        """Send only what changed, and add before removing so a failure never leaves no résumé."""
        known = {item["id"]: (item["label"], position) for position, item in enumerate(before)}
        for position, item in enumerate(resumes):
            if item["id"] not in known:
                accounts.supabase(
                    "POST", RESUMES, server=True, params={"on_conflict": "id"},
                    headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
                    json={
                        "id": item["id"], "user_id": self.account["id"], "file_name": item["name"],
                        "label": item["label"], "sha256": item["sha256"], "lines": item["lines"],
                        "content": b64encode(item["content"]).decode("ascii"), "position": position,
                    },
                )
            elif known[item["id"]] != (item["label"], position):
                accounts.supabase(
                    "PATCH", RESUMES, server=True, params={**self._mine, "id": f"eq.{item['id']}"},
                    headers={"Prefer": "return=minimal"}, json={"label": item["label"], "position": position},
                )
        if not set(known) - {item["id"] for item in resumes}:
            return
        keep = ",".join(item["id"] for item in resumes)
        params = {**self._mine, **({"id": f"not.in.({keep})"} if keep else {})}
        accounts.supabase("DELETE", RESUMES, server=True, params=params)

    def list_applications(self):
        return accounts.supabase(
            "GET", APPLICATIONS, account=self.account,
            params={**self._mine, "select": "*", "order": "created_at.desc"},
        )

    def save_application(self, draft, employer_name, details):
        rows = accounts.supabase(
            "POST", APPLICATIONS, server=True, params={"on_conflict": "user_id,job_id"},
            headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
            json=application_row(self.account, employer_name, draft, details),
        )
        if rows:
            return rows[0], True
        rows = accounts.supabase(
            "GET", APPLICATIONS, server=True,
            params={**self._mine, "job_id": f"eq.{draft['job_id']}", "limit": "1"},
        )
        if not rows:
            raise accounts.AccountError()
        return rows[0], False

    def update_application(self, application_id, **changes):
        check_changes(changes)
        rows = accounts.supabase(
            "PATCH", APPLICATIONS, server=True, params={"id": f"eq.{application_id}", **self._mine},
            headers={"Prefer": "return=representation"}, json=changes,
        )
        if not rows:
            raise accounts.AccountError(404)

    def record_usage(self, behavior, version, job_id, cost_usd=0):
        accounts.supabase(
            "POST", USAGE, server=True, headers={"Prefer": "return=minimal"},
            json={
                "user_id": self.account["id"], "behavior": behavior, "behavior_version": version,
                "job_id": job_id, "cost_usd": cost_usd,
            },
        )

    def usage_since(self, behavior, since):
        rows = accounts.supabase(
            "GET", USAGE, server=True,
            params={
                **self._mine, "behavior": f"eq.{behavior}", "created_at": f"gte.{since.isoformat()}",
                "select": "job_id",
            },
        )
        return {row["job_id"] for row in rows}

    def subscription(self):
        rows = accounts.supabase(
            "GET", SUBSCRIPTIONS, account=self.account,
            params={**self._mine, "select": "plan,status,stripe_customer_id,current_period_end", "limit": "1"},
        )
        return rows[0] if rows else None

    def referral_code(self):
        """This student's invite code, made on first use."""
        rows = accounts.supabase("GET", CODES, server=True, params={**self._mine, "select": "code"})
        if rows:
            return rows[0]["code"]
        for _ in range(3):
            code = new_code()
            rows = accounts.supabase(
                "POST", CODES, server=True, params={"on_conflict": "user_id"},
                headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
                json={"user_id": self.account["id"], "code": code},
            )
            if rows:
                return rows[0]["code"]
            rows = accounts.supabase("GET", CODES, server=True, params={**self._mine, "select": "code"})
            if rows:
                return rows[0]["code"]
        raise accounts.AccountError()

    def claim_referral(self, code):
        """Record who invited this new student. Returns False for an unknown code or the student's own."""
        rows = accounts.supabase(
            "GET", CODES, server=True, params={"code": f"eq.{code.upper()}", "select": "user_id", "limit": "1"},
        )
        if not rows or rows[0]["user_id"] == self.account["id"]:
            return False
        accounts.supabase(
            "POST", REFERRALS, server=True, params={"on_conflict": "referred_id"},
            headers={"Prefer": "resolution=ignore-duplicates,return=minimal"},
            json={"referrer_id": rows[0]["user_id"], "referred_id": self.account["id"]},
        )
        return True

    def complete_referral(self, when):
        accounts.supabase(
            "PATCH", REFERRALS, server=True,
            params={"referred_id": f"eq.{self.account['id']}", "completed_at": "is.null"},
            headers={"Prefer": "return=minimal"}, json={"completed_at": when.isoformat()},
        )

    def referrals(self):
        me = self.account["id"]
        rows = accounts.supabase(
            "GET", REFERRALS, server=True,
            params={"or": f"(referrer_id.eq.{me},referred_id.eq.{me})", "select": "referrer_id,referred_id,completed_at"},
        )
        return referral_counts(rows, me)

    def delete_everything(self):
        accounts.delete_user(self.account)


class DemoStore:
    """Session-only storage with the same rules as the database."""

    revision = None

    def __init__(self, account, data):
        self.account = account
        self.data = data
        data.setdefault("applications", [])
        data.setdefault("usage", [])

    def load_workspace(self):
        return self.data.get("workspace") or empty_workspace()

    def save_workspace(self, workspace, revision):
        self.data["workspace"] = workspace
        return (revision or 0) + 1

    def save_resumes(self, resumes, before):
        pass

    def list_applications(self):
        return list(reversed(self.data["applications"]))

    def save_application(self, draft, employer_name, details):
        row = application_row(self.account, employer_name, draft, details)
        for existing in self.data["applications"]:
            if existing["job_id"] == row["job_id"]:
                return existing, False
        row = {
            "id": str(uuid4()), "created_at": details["approved_at"], "tracking_status": None,
            "confirmed_at": None, "feedback": None, "feedback_note": None, **row,
        }
        self.data["applications"].append(row)
        return row, True

    def update_application(self, application_id, **changes):
        check_changes(changes)
        for row in self.data["applications"]:
            if row["id"] == application_id:
                row.update(changes)
                return
        raise accounts.AccountError(404)

    def record_usage(self, behavior, version, job_id, cost_usd=0):
        self.data["usage"].append({
            "behavior": behavior, "behavior_version": version, "job_id": job_id, "cost_usd": cost_usd,
            "created_at": datetime.now(timezone.utc),
        })

    def usage_since(self, behavior, since):
        return {
            row["job_id"] for row in self.data["usage"]
            if row["behavior"] == behavior and row["created_at"] >= since
        }

    def subscription(self):
        return self.data.get("subscription")

    def referral_code(self):
        return self.data.setdefault("referral_code", new_code())

    def claim_referral(self, code):
        return False

    def complete_referral(self, when):
        pass

    def referrals(self):
        return referral_counts(self.data.get("referrals", []), self.account["id"])

    def delete_everything(self):
        self.data.clear()


def check_changes(changes):
    if not changes or set(changes) - EDITABLE:
        raise ValueError("Unknown application field.")
    if changes.get("tracking_status") not in {None, *accounts.STATUSES}:
        raise ValueError("Unknown tracking status.")
    if changes.get("feedback") not in {None, "up", "down"}:
        raise ValueError("Unknown feedback.")
