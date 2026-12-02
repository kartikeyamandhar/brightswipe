"""Score how well a résumé fits a role, with reasons that can be checked."""

import json
import re
from pathlib import Path

from resume import parse, parse_month

ROOT = Path(__file__).resolve().parent
SKILLS = json.loads((ROOT / "skills.json").read_text(encoding="utf-8"))
BEHAVIORS = json.loads((ROOT / "behaviors.json").read_text(encoding="utf-8"))
WEIGHTS = BEHAVIORS["packages"]["match_score"]["settings"]


def _pattern(form, flags=re.IGNORECASE):
    return re.compile(rf"(?<![\w.+#/-]){re.escape(form)}(?![\w+#])(?!/\w)", flags)


_ALIASES = [
    (skill, _pattern(form)) for skill, forms in SKILLS["aliases"].items()
    for form in sorted(forms, key=len, reverse=True)
] + [
    (skill, _pattern(form, 0)) for skill, forms in SKILLS["exact_case"].items() for form in forms
]
_SECTION_ONLY = [
    (skill, _pattern(form, 0)) for skill, forms in SKILLS["skills_section_only"].items() for form in forms
]


def find_skills(text, in_skills_section=False):
    """Return {skill: matched text} for skills named in this text, without inference."""
    found = {}
    for skill, pattern in _ALIASES + (_SECTION_ONLY if in_skills_section else []):
        match = pattern.search(text)
        if match and skill not in found:
            found[skill] = match
    return {skill: match.group() for skill, match in sorted(found.items(), key=lambda item: item[1].start())}


def resume_facts(lines):
    """Map each skill to the résumé lines that support it."""
    items = parse(lines)
    named = {}
    for item in items:
        if item["role"] == "section" or item["id"] == 0:
            continue
        for skill in find_skills(item["text"], item["kind"] == "skills"):
            named.setdefault(skill, []).append(item["id"])
    implied = {}
    for skill, ids in named.items():
        for parent in SKILLS["implies"].get(skill, []):
            if parent not in named and parent not in implied:
                implied[parent] = {"from": skill, "ids": ids}
    return {"items": items, "named": named, "implied": implied}


def _level(graduation, window):
    if not window:
        return "open", None
    parsed = parse_month(graduation)
    if not parsed:
        return "unknown", None
    low, high = parse_month(window[0]), parse_month(window[1])
    return ("fits" if low <= parsed <= high else "outside"), parsed


def month_label(text):
    parsed = parse_month(text)
    names = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
             "October", "November", "December"]
    return f"{names[parsed[1] - 1]} {parsed[0]}" if parsed else text


def score_resume(facts, graduation, job):
    """Return the score and its evidence. Sponsorship is never part of the score."""
    by_id = {item["id"]: item for item in facts["items"]}
    have, missing, shown = [], [], 0
    earned = {"required": 0.0, "preferred": 0.0}
    for group in ("required", "preferred"):
        wanted = job[group]
        for skill in wanted:
            if skill in facts["named"]:
                ids, source = facts["named"][skill], None
            elif skill in facts["implied"]:
                ids, source = facts["implied"][skill]["ids"], facts["implied"][skill]["from"]
            else:
                missing.append({"skill": skill, "group": group})
                continue
            used = any(by_id[i]["role"] in {"bullet", "heading"} for i in ids)
            shown += used
            have.append({
                "skill": skill, "group": group, "from": source, "used": used,
                "line": ids[0], "evidence": by_id[ids[0]]["text"],
            })
        matched = sum(1 for item in have if item["group"] == group)
        # A posting that names no skills at all can't show a fit, so it earns half, not full, credit.
        earned[group] = matched / len(wanted) if wanted else 1.0 if job["required"] or job["preferred"] else 0.5
    level, _ = _level(graduation, job.get("grad_window"))
    level_value = {"fits": 1.0, "open": 1.0, "unknown": 0.5, "outside": 0.0}[level]
    evidence = shown / len(have) if have else 0.0
    total = (
        WEIGHTS["required"] * earned["required"] + WEIGHTS["preferred"] * earned["preferred"]
        + WEIGHTS["level"] * level_value + WEIGHTS["evidence"] * evidence
    )
    return {
        "score": max(0, min(100, round(total))), "have": have, "missing": missing, "level": level,
        "parts": {
            "required": round(WEIGHTS["required"] * earned["required"]),
            "preferred": round(WEIGHTS["preferred"] * earned["preferred"]),
            "level": round(WEIGHTS["level"] * level_value),
            "evidence": round(WEIGHTS["evidence"] * evidence),
        },
    }


def join_words(words):
    words = list(words)
    if len(words) < 2:
        return "".join(words)
    return f"{', '.join(words[:-1])} and {words[-1]}"


def reason(result, job, graduation):
    """One or two plain sentences, each backed by the résumé or the posting."""
    parts = []
    have = [item["skill"] + (f" (from {item['from']})" if item["from"] else "") for item in result["have"]]
    if have:
        parts.append(f"Your résumé shows {join_words(have[:4])}.")
    missing = [item["skill"] for item in result["missing"] if item["group"] == "required"]
    if missing:
        parts.append(f"{'The posting also requires' if have else 'The posting requires'} {join_words(missing[:3])}.")
    if result["level"] == "outside":
        low, high = job["grad_window"]
        parts.append(
            f"It asks for graduation between {month_label(low)} and {month_label(high)}; "
            f"your profile says {month_label(graduation)}."
        )
    if not job["required"] and not job["preferred"]:
        parts.append("The posting doesn’t name specific skills, so skills count for half.")
    return " ".join(parts) or "BrightSwipe found no listed skills in your résumé for this role."


def best_resume(resumes, graduation, job):
    """Return (index, result) of the best-fitting résumé. Ties keep the student's order."""
    best = None
    for index, resume in enumerate(resumes):
        result = score_resume(resume_facts(resume["lines"]), graduation, job)
        if best is None or result["score"] > best[1]["score"]:
            best = index, result
    return best


def rank_feed(catalog, profile, today, hidden=()):
    """Open roles, best match first. Roles that rule out sponsorship rank below the rest.

    Ranking reads the posting only. The student's own sponsorship answer is used to
    fill matching questions and nothing else.
    """
    graduation = profile["fields"].get("graduation", "")
    facts = [resume_facts(resume["lines"]) for resume in profile["resumes"]]
    feed = []
    for employer in catalog["employers"]:
        if not employer["active"]:
            continue
        for job in employer["jobs"]:
            if not is_open(job, today) or job["id"] in hidden:
                continue
            results = [score_resume(fact, graduation, job) for fact in facts]
            index = max(range(len(results)), key=lambda i: (results[i]["score"], -i))
            feed.append({
                "employer": employer, "job": job, "resume": index, "result": results[index],
                "reason": reason(results[index], job, graduation),
            })
    feed.sort(key=lambda role: (bool(role["job"]["sponsorship"].get("excludes")), -role["result"]["score"], role["job"]["title"]))
    return feed


def is_open(job, today):
    return bool(job["open"]) and (not job.get("closes") or today.isoformat() <= job["closes"])
