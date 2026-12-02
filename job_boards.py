"""Live roles from public Greenhouse and Ashby job boards, refreshed every 30 minutes.

Only US software engineering internships and new-grad roles are kept. Each posting is
turned into the same shape as a role in catalog.json, so matching, tailoring, and the
application flow treat live and sample roles alike. Applying is still simulated.

Greenhouse publishes each posting's application questions, so those are the real form.
Ashby doesn't publish them without the employer's key, so Ashby roles use a standard set
and say so.
"""

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

import requests

import accounts
from matching import find_skills

ROOT = Path(__file__).resolve().parent
BOARDS = json.loads((ROOT / "boards.json").read_text(encoding="utf-8"))
REFRESH = timedelta(minutes=BOARDS["refresh_minutes"])
SNAPSHOTS = "/rest/v1/brightswipe_job_snapshots"
GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board"
TIMEOUT = 15
CONFIRMATION_SECONDS = 30  # The simulated employer confirmation, as with the sample employers.
ASHBY_FORM = ["authorization", "sponsorship", "relocate", "portfolio", "demographics", "disability"]
MAX_SKILLS = 6

# Titles -----------------------------------------------------------------------------

_EARLY = re.compile(
    r"\b(intern|interns|internship|co-?op|new[- ]grad(uate)?s?|university grad(uate)?s?|early[- ]career|"
    r"entry[- ]level|campus|recent grad(uate)?s?)\b", re.I)
_SOFTWARE = re.compile(r"\b(software|swe|developer|engineer|engineers|engineering|machine learning)\b", re.I)
_EXCLUDE = re.compile(
    r"\b(high school|ph\.?d|senior|staff|principal|manager|director|lead|head of|hardware|electrical|mechanical|"
    r"manufacturing|industriali[sz]ation|quality|technician|test (&|and) evaluation|analyst|recruit\w*|sales|"
    r"account|marketing|designer|it engineer|business systems|embedded|support|scientist|people|transformation|"
    r"systems engineering|solutions|customer|field|process|civil|chemical|biomedical|aerospace)\b", re.I)


def wanted_title(title):
    return bool(_EARLY.search(title) and _SOFTWARE.search(title) and not _EXCLUDE.search(title))


def role_kind(title, employment_type=None):
    if employment_type == "Intern" or re.search(r"\b(intern|interns|internship|co-?op)\b", title, re.I):
        return "Internship"
    return "Entry level"


# Locations --------------------------------------------------------------------------

_STATES = set(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK "
    "OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
_US_WORDS = re.compile(
    r"\b(united states|usa|u\.s\.a?\.?|us|america|san francisco|new york|nyc|seattle|bay area|silicon valley|"
    r"los angeles|boston|chicago|austin|denver|atlanta|palo alto|mountain view|menlo park|sunnyvale|san jose|"
    r"san mateo|redmond|bellevue|washington,? d\.?c\.?|pittsburgh|philadelphia|miami|portland|salt lake city|"
    r"san diego|dallas|houston|phoenix|minneapolis|detroit|raleigh|nashville)\b", re.I)


_ABROAD = re.compile(
    r"\b(canada|toronto|vancouver|montr[eé]al|ontario|quebec|london|uk|united kingdom|england|ireland|dublin|india|"
    r"bangalore|bengaluru|hyderabad|germany|berlin|munich|amsterdam|netherlands|zurich|switzerland|singapore|japan|"
    r"tokyo|australia|sydney|mexico|brazil|poland|warsaw|aarhus|denmark|belgrade|serbia|paris|france|israel|"
    r"tel aviv|spain|madrid|barcelona|lisbon|portugal|sweden|stockholm|korea|seoul|china|taiwan)\b|,\s*(ON|BC|QC|AB)\b")


def us_location(*names):
    """True if any listed location is in the US. Unclear remote listings count only when they say US."""
    for name in names:
        for part in re.split(r";|\||/|•|\bor\b", name or ""):
            if _ABROAD.search(part) and not re.search(r"\b(united states|usa|us)\b", part, re.I):
                continue
            if _US_WORDS.search(part):
                return True
            if any(code in _STATES for code in re.findall(r",\s*([A-Z]{2})\b", part)):
                return True
    return False


# Posting text -----------------------------------------------------------------------

_BLOCKS = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "tr", "section", "ul", "ol"}
_BOLD = {"strong", "b", "h1", "h2", "h3", "h4", "h5", "h6"}


class _Text(HTMLParser):
    """HTML to lines. Each line notes whether it was a list item and whether it was all bold (a heading)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines, self.text, self.plain, self.bold, self.item = [], [], False, 0, False

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.text)).strip()
        if text:
            self.lines.append({"text": text, "item": self.item, "heading": not self.plain and len(text) < 90})
        self.text, self.plain, self.item = [], False, False

    def handle_starttag(self, tag, attrs):
        if tag in _BLOCKS:
            self.flush()
        if tag == "li":
            self.item = True
        if tag in _BOLD:
            self.bold += 1

    def handle_endtag(self, tag):
        if tag in _BOLD:
            self.bold = max(0, self.bold - 1)
        if tag in _BLOCKS:
            self.flush()

    def handle_data(self, data):
        if data.strip() and not self.bold:
            self.plain = True
        self.text.append(data)


def posting_lines(html=None, plain=None):
    if html:
        parser = _Text()
        parser.feed(unescape(html) if "&lt;" in html else html)
        parser.flush()
        return parser.lines
    lines = []
    for raw in (plain or "").splitlines():
        text = raw.strip()
        if not text:
            continue
        item = bool(re.match(r"^[•\-*–]\s+", text))
        text = re.sub(r"^[•\-*–]\s+", "", text)
        lines.append({"text": text, "item": item, "heading": text.isupper() or (len(text) < 60 and text.endswith(":"))})
    return lines


_PREFERRED = re.compile(r"prefer|nice to have|nice-to-have|bonus|plus|good to have|ideal|stand out|great if|extra", re.I)
_REQUIRED = re.compile(
    r"requir|qualif|you have|you bring|looking for|about you|you'?ll need|must|minimum|basic|who you are|"
    r"you might be|what we look|skills|experience|you should|we expect|you are", re.I)
_DUTIES = re.compile(r"you'?ll do|you will|responsib|what you'?ll|the role|day to day|in this role|you'?ll work|impact", re.I)


def sections(lines):
    """Label each line by the heading above it: required, preferred, duties, or other."""
    current, labeled = "other", []
    for line in lines:
        if line["heading"] and not line["item"]:
            heading = line["text"].replace("’", "'")
            current = (
                "preferred" if _PREFERRED.search(heading) else "required" if _REQUIRED.search(heading)
                else "duties" if _DUTIES.search(heading) else "other"
            )
            continue
        labeled.append((current, line))
    return labeled


def posting_skills(labeled, employer_name=""):
    """Skills under requirement headings are required, under nice-to-have headings helpful.

    The employer's own name is never a skill (Figma, MongoDB).
    """
    def found(kinds):
        skills = []
        for kind, line in labeled:
            if kind in kinds:
                skills += [
                    skill for skill in find_skills(line["text"])
                    if skill not in skills and skill.casefold() != employer_name.casefold()
                ]
        return skills

    required = found({"required"})
    preferred = [skill for skill in found({"preferred"}) if skill not in required]
    if not required:
        required = [skill for skill in found({"duties", "other"}) if skill not in preferred]
    return required[:MAX_SKILLS], preferred[:MAX_SKILLS]


def summary(labeled, limit=420):
    """The first plain paragraph that describes the role, cut at a sentence."""
    paragraphs = [line["text"] for kind, line in labeled if not line["item"] and len(line["text"]) > 80]
    role = [text for text in paragraphs if re.search(r"\b(you|intern|role|team|engineer)", text, re.I)]
    text = (role or paragraphs or [""])[0]
    if len(text) <= limit:
        return text
    cut = text[:limit]
    return (cut[: cut.rfind(". ") + 1] or cut.rsplit(" ", 1)[0] + "…").strip()


def duties(labeled, count=4):
    items = [line["text"] for kind, line in labeled if line["item"] and kind == "duties"]
    items = items or [line["text"] for kind, line in labeled if line["item"]]
    return [text if len(text) <= 180 else text[:177].rsplit(" ", 1)[0] + "…" for text in items[:count]]


# Sponsorship ------------------------------------------------------------------------

_NO_SPONSOR = re.compile(
    r"(?:not|unable to|cannot|can'?t|won'?t|will not|do not|does not|don'?t|doesn'?t|are not able to|is not able to)"
    r"\s+(?:\w+\s+){0,5}?(?:sponsor\w*)"
    r"|without (?:the need for |requiring |needing |a need for )?(?:\w+\s+){0,4}?sponsorship"
    r"|\bno (?:\w+\s+)?sponsorship"
    r"|sponsorship (?:is )?not (?:available|offered|provided)"
    r"|must be (?:a )?u\.?s\.? citizen"
    r"|(?:requires?|eligible (?:for|to obtain)|obtain|hold|maintain) (?:an? )?(?:active )?(?:u\.?s\.? )?"
    r"(?:government |security )clearance", re.I)
_SPONSOR = re.compile(
    r"sponsorship (?:is |may be |will be )?(?:available|offered|provided|considered)"
    r"|(?:will|can|may|able to|happy to|open to|do) (?:\w+\s+){0,2}?sponsor"
    r"|(?:offer|provide|support)s? (?:\w+\s+){0,2}?(?:visa|immigration) sponsorship", re.I)


def sponsorship(text):
    """What the posting itself says. It labels the role and never answers a question for the student."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
        if not re.search(r"sponsor|citizen|clearance", sentence, re.I) or re.search(r"export", sentence, re.I):
            continue
        quote = sentence.strip()[:240]
        if _NO_SPONSOR.search(sentence):
            return {"label": "Stated", "summary": "Won’t sponsor", "excludes": True, "detail": f"The posting says: “{quote}”"}
        if _SPONSOR.search(sentence):
            return {"label": "Stated", "summary": "May sponsor", "detail": f"The posting says: “{quote}”"}
    return {"label": "Unknown", "summary": "Posting doesn’t say", "detail": "The posting doesn’t mention visa sponsorship."}


# Graduation window ------------------------------------------------------------------

_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_SEASONS = {"winter": (12, 3), "spring": (3, 6), "summer": (6, 8), "fall": (9, 12), "autumn": (9, 12)}
_WHEN = r"(winter|spring|summer|fall|autumn|jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)\.?,?\s+(20\d\d)"
_WINDOW = re.compile(rf"(?:graduat\w*|grad(?:uation)? (?:year|date)|new grad)[^.\n]{{0,60}}?{_WHEN}"
                     rf"(?:\s*(?:-|–|to|and|through|or)\s*{_WHEN})?", re.I)


def _bounds(word, year):
    word, year = word.lower(), int(year)
    if word in _SEASONS:
        low, high = _SEASONS[word]
        return (f"{year - 1}-12" if word == "winter" else f"{year}-{low:02d}"), f"{year}-{high:02d}"
    month = _MONTHS.index(word[:3]) + 1
    return f"{year}-{month:02d}", f"{year}-{month:02d}"


def grad_window(text):
    """The graduation dates the posting asks for, as [earliest, latest] months. Open ends are far dates."""
    match = _WINDOW.search(text)
    if not match:
        return None
    low, high = _bounds(match.group(1), match.group(2))
    if match.group(3):
        high = _bounds(match.group(3), match.group(4))[1]
    else:
        lead = match.group(0)[: match.start(1) - match.start(0)][-25:]
        after = text[match.end(): match.end() + 25]
        if re.search(r"\b(by|before|no later than|prior to)\s*$", lead, re.I) or re.search(r"^\W*or (earlier|before)", after, re.I):
            low = "2000-01"
        elif re.search(r"\b(after|from)\s*$", lead, re.I) or re.search(r"^\W*(or later|or after|and later|onwards?)", after, re.I):
            high = "2099-12"
    return [low, high] if low <= high else None


# Greenhouse application questions ---------------------------------------------------

_PROFILE_FIELDS = {
    "first_name", "last_name", "preferred_name", "email", "phone", "resume", "resume_text", "cover_letter",
    "cover_letter_text", "longitude", "latitude", "location",
}
_EEO_LABELS = {
    "veteranstatus": "Veteran status", "disabilitystatus": "Disability status", "gender": "Gender",
    "race": "Race", "hispanic_ethnicity": "Hispanic or Latino",
}


def greenhouse_questions(board, detail):
    """The posting's real questions, minus the ones the profile and résumé already cover."""
    found = {}
    asked = [*(detail.get("questions") or []), *(detail.get("location_questions") or [])]
    eeo = [
        {**item, "eeo": True} for block in detail.get("compliance") or [] for item in block.get("questions") or []
    ]
    for item in [*asked, *eeo]:
        fields = item.get("fields") or []
        if not fields or fields[0]["name"] in _PROFILE_FIELDS:
            continue
        field = fields[0]
        kind = field["type"]
        if kind in {"input_file", "input_hidden"}:
            continue
        label = (item.get("label") or "").strip()
        if item.get("eeo"):
            label = _EEO_LABELS.get(label.casefold().replace(" ", ""), re.sub(r"(?<=[a-z])(?=[A-Z])", " ", label))
        if not label:
            continue
        question = {"text": label, "type": "text", "required": bool(item.get("required"))}
        if kind.startswith("multi_value"):
            choices = [str(value["label"]).strip() for value in field.get("values") or [] if str(value.get("label", "")).strip()]
            if not choices:
                continue
            question.update(type="choice", choices=choices)
        elif kind == "textarea":
            question["long"] = True
        if item.get("eeo"):
            question.update(sensitive="Demographics", required=False)
        found[f"gh:{board}:{field['name']}"] = question
    return found


# Fetching ---------------------------------------------------------------------------

def _get(url):
    response = requests.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()


def employer_for(board):
    prefix = "gh" if board["source"] == "greenhouse" else "ab"
    site = (
        f"https://job-boards.greenhouse.io/{board['board']}" if board["source"] == "greenhouse"
        else f"https://jobs.ashbyhq.com/{board['board']}"
    )
    return {
        "id": f"{prefix}-{board['board']}", "name": board["name"], "monogram": board["name"][:1].upper(),
        "description": "", "active": True, "source": board["source"], "confirmation_seconds": CONFIRMATION_SECONDS,
        "stages": [{"after_hours": 0, "stage": "Application received"}, {"after_hours": 20, "stage": "In review"}],
        "apply_url": site, "jobs": [],
    }


def role(employer, job_id, title, location, kind, lines, plain, url, form, closes=None, form_source="employer"):
    labeled = sections(lines)
    required, preferred = posting_skills(labeled, employer["name"])
    return {
        "id": job_id, "title": re.sub(r"\s+", " ", title).strip(), "location": (location or "Location not listed")[:90],
        "kind": kind, "open": True, "closes": closes, "sponsorship": sponsorship(plain),
        "description": summary(labeled), "work": duties(labeled), "required": required, "preferred": preferred,
        "grad_window": grad_window(f"{title}\n{plain}"), "form": form, "url": url, "form_source": form_source,
    }


def fetch_greenhouse(board, pool):
    employer, questions = employer_for(board), {}
    listing = _get(f"{GREENHOUSE}/{board['board']}/jobs?content=true")["jobs"]
    kept = [
        job for job in listing
        if wanted_title(job["title"]) and us_location(
            (job.get("location") or {}).get("name"), *(office.get("location") or office.get("name") for office in job.get("offices") or [])
        )
    ]
    details = pool.map(lambda job: _get(f"{GREENHOUSE}/{board['board']}/jobs/{job['id']}?questions=true"), kept)
    for job, detail in zip(kept, details):
        found = greenhouse_questions(board["board"], detail)
        questions.update(found)
        lines = posting_lines(html=job.get("content") or "")
        deadline = (job.get("application_deadline") or "")[:10] or None
        location = (job.get("location") or {}).get("name") or ""
        if not us_location(location):
            location = "; ".join(office.get("location") or office["name"] for office in job.get("offices") or []) or location
        employer["jobs"].append(role(
            employer, f"gh-{board['board']}-{job['id']}", job["title"], location,
            role_kind(job["title"]), lines, "\n".join(line["text"] for line in lines), job.get("absolute_url"),
            list(found), closes=deadline,
        ))
    return employer, questions


def fetch_ashby(board, pool=None):
    employer = employer_for(board)
    listing = _get(f"{ASHBY}/{board['board']}?includeCompensation=false").get("jobs", [])
    for job in listing:
        if not job.get("isListed", True) or not wanted_title(job["title"]):
            continue
        places = [job.get("location"), *(item.get("location") for item in job.get("secondaryLocations") or [])]
        countries = [
            ((item.get("address") or {}).get("postalAddress") or {}).get("addressCountry")
            for item in [job, *(job.get("secondaryLocations") or [])]
        ]
        if not (us_location(*places) or "United States" in countries):
            continue
        lines = posting_lines(html=job.get("descriptionHtml"), plain=job.get("descriptionPlain"))
        plain = job.get("descriptionPlain") or "\n".join(line["text"] for line in lines)
        location = job.get("location") + (" (remote)" if job.get("isRemote") and "remote" not in job.get("location", "").lower() else "")
        employer["jobs"].append(role(
            employer, f"ab-{board['board']}-{job['id']}", job["title"], location,
            role_kind(job["title"], job.get("employmentType")), lines, plain, job.get("jobUrl"), list(ASHBY_FORM),
            form_source="standard",
        ))
    return employer, {}


def fetch_all(boards=None, now=None):
    """Read every board. A board that fails is skipped and named in `errors`."""
    boards = boards or BOARDS["boards"]
    employers, questions, errors = [], {}, []
    with ThreadPoolExecutor(8) as pool, ThreadPoolExecutor(8) as inner:
        fetchers = {"greenhouse": fetch_greenhouse, "ashby": fetch_ashby}

        def one(board):
            try:
                return fetchers[board["source"]](board, inner)
            except (requests.RequestException, KeyError, TypeError, ValueError):
                return None

        for board, result in zip(boards, pool.map(one, boards)):
            if result is None:
                errors.append(board["name"])
                employers.append(employer_for(board))
                continue
            employer, found = result
            employers.append(employer)
            questions.update(found)
    return {
        "fetched_at": (now or datetime.now(timezone.utc)).isoformat(), "employers": employers,
        "questions": questions, "errors": errors,
    }


# The 30-minute cache ----------------------------------------------------------------

_lock = threading.Lock()
_cache = {"live": None, "merged": None, "base": None, "next_try": datetime.min.replace(tzinfo=timezone.utc)}
RETRY = timedelta(minutes=3)


def _fresh(snapshot, now):
    return bool(snapshot) and now - datetime.fromisoformat(snapshot["fetched_at"]) < REFRESH


def load_snapshot():
    if not accounts.configured():
        return None
    try:
        rows = accounts.supabase("GET", SNAPSHOTS, server=True, params={"id": "eq.1", "select": "catalog"})
    except accounts.AccountError:
        return None
    return rows[0]["catalog"] if rows else None


def save_snapshot(snapshot):
    if not accounts.configured():
        return
    try:
        accounts.supabase(
            "POST", SNAPSHOTS, server=True, params={"on_conflict": "id"},
            headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
            json={"id": 1, "catalog": snapshot, "fetched_at": snapshot["fetched_at"]},
        )
    except accounts.AccountError:
        pass


def refresh(now=None, force=False):
    """Return roles no older than 30 minutes. Servers share one snapshot through the database when it's set up.

    If every board fails, the last good roles stay up rather than an empty feed.
    """
    now = now or datetime.now(timezone.utc)
    with _lock:
        if not force and _cache["live"] and now < _cache["next_try"]:
            return _cache["live"]
        stored = None if force else load_snapshot()
        if _fresh(stored, now):
            fetched_at = datetime.fromisoformat(stored["fetched_at"])
            _cache.update(live=stored, merged=None, next_try=fetched_at + REFRESH)
            return stored
        fetched = fetch_all(now=now)
        if len(fetched["errors"]) == len(fetched["employers"]):
            # Every board failed. Keep what we had, and try again in a few minutes.
            kept = _cache["live"] or stored or fetched
            _cache.update(live=kept, merged=None, next_try=now + RETRY)
            return kept
        save_snapshot(fetched)
        _cache.update(live=fetched, merged=None, next_try=now + REFRESH)
        return fetched


def live_catalog(sample):
    """The live roles with the sample catalog's profile fields and common questions."""
    live = refresh()
    if _cache["merged"] is None or _cache["base"] is not sample or _cache["merged"]["fetched_at"] != live["fetched_at"]:
        _cache.update(
            base=sample,
            merged={
                "questions": {**sample["questions"], **live["questions"]},
                "profile_fields": sample["profile_fields"], "common_questions": sample["common_questions"],
                "employers": live["employers"], "fetched_at": live["fetched_at"], "errors": live["errors"],
            },
        )
    return _cache["merged"]
