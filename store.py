"""Where a student's workspace and applications live.

SupabaseStore keeps them across visits. DemoStore holds them in the browser session
so the prototype can be tried without an account. Both expose the same methods.
"""

from base64 import b64decode, b64encode
from datetime import datetime, timezone
from uuid import uuid4

import accounts

APPLICATIONS = "/rest/v1/brightswipe_applications"
WORKSPACES = "/rest/v1/brightswipe_workspaces"
RESUMES = "/rest/v1/brightswipe_resumes"
USAGE = "/rest/v1/brightswipe_usage"
WORKSPACE_KEYS = ("profile", "drafts", "skipped", "employer_accounts")
EDITABLE = {"tracking_status", "confirmed_at", "feedback", "feedback_note"}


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
    def __init__(self, account):
        self.account = account

    @property
    def _mine(self):
        return {"user_id": f"eq.{self.account['id']}"}

    def load_workspace(self):
        rows = accounts.supabase(
            "GET", WORKSPACES, account=self.account,
            params={**self._mine, "select": ",".join(WORKSPACE_KEYS), "limit": "1"},
        )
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

    def save_workspace(self, workspace):
        profile = workspace["profile"]
        stored = {key: workspace[key] for key in WORKSPACE_KEYS}
        if profile:
            stored["profile"] = {key: value for key, value in profile.items() if key != "resumes"}
        accounts.supabase(
            "POST", WORKSPACES, server=True, params={"on_conflict": "user_id"},
            headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
            json={"user_id": self.account["id"], **stored, "updated_at": datetime.now(timezone.utc).isoformat()},
        )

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

    def delete_everything(self):
        accounts.delete_user(self.account)


class DemoStore:
    """Session-only storage with the same rules as the database."""

    def __init__(self, account, data):
        self.account = account
        self.data = data
        data.setdefault("applications", [])
        data.setdefault("usage", [])

    def load_workspace(self):
        return self.data.get("workspace") or empty_workspace()

    def save_workspace(self, workspace):
        self.data["workspace"] = workspace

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

    def delete_everything(self):
        self.data.clear()


def check_changes(changes):
    if not changes or set(changes) - EDITABLE:
        raise ValueError("Unknown application field.")
    if changes.get("tracking_status") not in {None, *accounts.STATUSES}:
        raise ValueError("Unknown tracking status.")
    if changes.get("feedback") not in {None, "up", "down"}:
        raise ValueError("Unknown feedback.")
