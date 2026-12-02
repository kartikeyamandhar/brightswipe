import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture
def now():
    return datetime(2026, 11, 30, 12, tzinfo=timezone.utc)


@pytest.fixture
def catalog():
    import json

    return json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))


@pytest.fixture
def jobs(catalog):
    return {job["id"]: job for employer in catalog["employers"] for job in employer["jobs"]}


def sample(label):
    from resume import read_lines

    path = ROOT / "sample_resumes" / f"Jordan-Lee-{label}.pdf"
    return read_lines(path.name, path.read_bytes())


@pytest.fixture
def backend():
    return sample("Backend")


@pytest.fixture
def profile(catalog):
    recent = "2026-11-20T00:00:00+00:00"
    values = {"remote": "Yes", "availability": "June", "authorization": "Yes", "sponsorship": "Yes", "demographics": "No"}
    return {
        "fields": {
            "email": "a@b.edu", "name": "A B", "phone": "1", "school": "S", "graduation": "June 2028", "location": "LA, CA",
        },
        "confirmed": {key: recent for key in ("name", "phone", "school", "graduation", "location")},
        "answers": [
            {**catalog["questions"][key], "value": value, "confirmed_at": recent, "origin": "profile"}
            for key, value in values.items()
        ],
        "resumes": [],
    }
