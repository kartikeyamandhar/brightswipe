from time import time

import pytest

import accounts
from store import DemoStore, SupabaseStore, empty_workspace

UID = "11111111-1111-4111-8111-111111111111"
ACCOUNT = {"id": UID, "email": "a@b.edu", "access_token": "at", "refresh_token": "rt", "expires_at": time() + 999}
DRAFT = {"email": "A@b.edu", "job_id": "j", "job_title": "T", "started_at": "2026-11-30T00:00:00+00:00", "behavior_version": "1.0.0"}
DETAILS = {"approved_at": "2026-11-30T00:05:00+00:00", "snapshot": {}, "match_score": 90}


@pytest.fixture
def calls(monkeypatch):
    for key, value in {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_PUBLISHABLE_KEY": "pub", "SUPABASE_SECRET_KEY": "sec"}.items():
        monkeypatch.setenv(key, value)
    log, answers = [], []

    class Response:
        def __init__(self, status, body):
            self.status_code, self.body, self.content = status, body, b"x" if body is not None else b""

        def json(self):
            return self.body

    def request(method, url, **kwargs):
        log.append({"method": method, "path": url.removeprefix("https://x.supabase.co"), **kwargs})
        status, body = answers.pop(0) if answers else (200, [])
        return Response(status, body)

    monkeypatch.setattr(accounts.requests, "request", request)
    return log, answers


def test_writes_use_the_server_key_and_are_scoped_to_the_student(calls):
    log, answers = calls
    answers += [(201, [{"revision": 1}]), (201, [{"id": UID}]), (200, [{}]), (201, None), (200, []), (200, None)]
    store = SupabaseStore(ACCOUNT)
    store.save_workspace(empty_workspace(), None)
    store.save_application(DRAFT, "E", DETAILS)
    store.update_application("x", feedback="up")
    store.record_usage("resume_tailoring", "1.0.0", "j")
    store.save_resumes([], [{"id": "gone", "label": "l"}])
    for call in log:
        assert call["headers"]["apikey"] == "sec"
        scoped = (call.get("params") or {}).get("user_id") == f"eq.{UID}" or (call.get("json") or {}).get("user_id") == UID
        assert scoped, call["path"]


def test_reads_use_the_students_own_token(calls):
    log, _ = calls
    SupabaseStore(ACCOUNT).list_applications()
    assert log[0]["headers"] == {"apikey": "pub", "Authorization": "Bearer at"}


def test_second_application_to_a_role_returns_the_first(calls):
    _, answers = calls
    answers += [(201, []), (200, [{"id": "first"}])]
    assert SupabaseStore(ACCOUNT).save_application(DRAFT, "E", DETAILS) == ({"id": "first"}, False)


def test_resumes_are_saved_before_old_ones_are_removed(calls):
    log, answers = calls
    answers += [(500, None)]
    item = {"id": "r1", "name": "n", "label": "l", "sha256": "s", "lines": [], "content": b"x"}
    with pytest.raises(accounts.AccountError):
        SupabaseStore(ACCOUNT).save_resumes([item], [{"id": "old", "label": "l"}])
    assert [call["method"] for call in log] == ["POST"]


def test_workspace_round_trip_rebuilds_resume_bytes(calls):
    _, answers = calls
    answers += [
        (200, [{"profile": {"fields": {}}, "drafts": {}, "skipped": [], "employer_accounts": {}}]),
        (200, [{"id": "r", "file_name": "n.pdf", "label": "L", "sha256": "s", "lines": ["a"], "content": "aGk="}]),
    ]
    assert SupabaseStore(ACCOUNT).load_workspace()["profile"]["resumes"][0]["content"] == b"hi"


def test_stored_profile_never_contains_file_bytes(calls):
    log, answers = calls
    answers += [(201, [{"revision": 1}])]
    space = {**empty_workspace(), "profile": {"fields": {}, "resumes": [{"content": b"x"}]}}
    SupabaseStore(ACCOUNT).save_workspace(space, None)
    assert "resumes" not in log[0]["json"]["profile"] and "resumes" in space["profile"]


def test_saving_over_a_newer_save_from_another_tab_is_refused(calls):
    log, answers = calls
    answers += [(200, [])]
    with pytest.raises(accounts.Conflict):
        SupabaseStore(ACCOUNT).save_workspace(empty_workspace(), 4)
    assert log[0]["method"] == "PATCH" and log[0]["params"]["revision"] == "eq.4" and log[0]["json"]["revision"] == 5


def test_a_save_that_matches_the_loaded_revision_moves_it_on(calls):
    _, answers = calls
    answers += [(200, [{"revision": 5}])]
    assert SupabaseStore(ACCOUNT).save_workspace(empty_workspace(), 4) == 5


def test_a_first_save_loses_to_a_workspace_created_meanwhile(calls):
    log, answers = calls
    answers += [(201, [])]
    with pytest.raises(accounts.Conflict):
        SupabaseStore(ACCOUNT).save_workspace(empty_workspace(), None)
    assert "ignore-duplicates" in log[0]["headers"]["Prefer"]


def test_loading_remembers_the_revision(calls):
    _, answers = calls
    answers += [(200, [{"profile": None, "drafts": {}, "skipped": [], "employer_accounts": {}, "revision": 7}])]
    store = SupabaseStore(ACCOUNT)
    assert "revision" not in store.load_workspace() and store.revision == 7


@pytest.mark.parametrize("changes", [{}, {"user_id": "x"}, {"feedback": "meh"}, {"tracking_status": "Hired"}])
def test_unexpected_changes_are_refused(changes):
    with pytest.raises(ValueError):
        SupabaseStore(ACCOUNT).update_application("x", **changes)


def test_another_students_email_is_refused():
    with pytest.raises(accounts.AccountError):
        DemoStore(ACCOUNT, {}).save_application({**DRAFT, "email": "c@d.edu"}, "E", DETAILS)


def test_demo_store_has_the_same_one_per_role_rule():
    store = DemoStore(ACCOUNT, {})
    first, created = store.save_application(DRAFT, "E", DETAILS)
    again, repeated = store.save_application(DRAFT, "E", DETAILS)
    assert created and not repeated and first["id"] == again["id"] and len(store.list_applications()) == 1
    store.update_application(first["id"], feedback="down")
    assert store.list_applications()[0]["feedback"] == "down"


def test_deleting_removes_the_sign_in(calls):
    log, answers = calls
    answers += [(200, None)]
    SupabaseStore(ACCOUNT).delete_everything()
    assert (log[0]["method"], log[0]["path"]) == ("DELETE", f"/auth/v1/admin/users/{UID}")


USER = {"id": UID, "email": "a@b.edu", "email_confirmed_at": "2026-01-01"}


def test_restore_uses_a_live_token_without_rotating(calls):
    log, answers = calls
    answers += [(200, USER)]
    assert accounts.restore_session("at", "rt")["email"] == "a@b.edu" and len(log) == 1


@pytest.mark.parametrize("access,first", [("old", [(401, None)]), ("", [])])
def test_restore_renews_an_expired_token(calls, access, first):
    _, answers = calls
    answers += [*first, (200, {"user": USER, "access_token": "n", "refresh_token": "m", "expires_in": 3600})]
    assert accounts.restore_session(access, "rt")["refresh_token"] == "m"


def test_restore_does_not_burn_the_refresh_token_during_an_outage(calls):
    log, answers = calls
    answers += [(503, None)]
    with pytest.raises(accounts.AccountError):
        accounts.restore_session("at", "rt")
    assert len(log) == 1


@pytest.mark.parametrize("email,domains,ok", [
    ("a@ucla.edu", "", True), ("a@ucla.edu", "ucla.edu", True), ("a@g.ucla.edu", "ucla.edu", True), ("a@notucla.edu", "ucla.edu", False),
    ("a@gmail.com", "ucla.edu,usc.edu", False), ("a@gmail.com", "", True), ("nope", "", False), ("a" * 300 + "@b.co", "", False),
    ("a@cs.example.edu", ".edu", True),
])
def test_university_email_rule(monkeypatch, email, domains, ok):
    monkeypatch.setenv("BRIGHTSWIPE_EMAIL_DOMAINS", domains)
    assert accounts.allowed_email(email)[0] is ok


def test_saving_an_unchanged_profile_sends_no_files(calls):
    log, _ = calls
    item = {"id": "r1", "name": "n", "label": "l", "sha256": "s", "lines": [], "content": b"x"}
    SupabaseStore(ACCOUNT).save_resumes([item], [item])
    assert log == []
    SupabaseStore(ACCOUNT).save_resumes([{**item, "label": "new"}], [item])
    assert [(call["method"], call["json"]) for call in log] == [("PATCH", {"label": "new", "position": 0})]


def test_token_expiry_reads_the_token():
    from base64 import urlsafe_b64encode

    body = urlsafe_b64encode(b'{"exp": 2000000000}').decode().rstrip("=")
    assert accounts.token_expiry(f"h.{body}.s") == 2000000000
    assert abs(accounts.token_expiry("opaque") - time() - 300) < 5
