"""Suggest résumé edits for one role, using only what the student already said.

Every suggestion carries the lines it came from. `grounded` rejects any edit that
adds a word or number those lines don't contain, and it runs both when edits are
suggested and again when the tailored file is written.
"""

import re

from matching import BEHAVIORS, SKILLS, find_skills, resume_facts
from resume import BULLET, build_docx, digest, edit_docx, entries, parse

MAX_CONFIRMATIONS = BEHAVIORS["packages"]["resume_tailoring"]["settings"]["max_confirmations"]
_CONNECTORS = {"using", "and", "with"}
# Small words a reworded bullet may add. None of them makes a claim on its own.
_REWORD_WORDS = _CONNECTORS | {"in", "to", "for", "by", "the", "a", "an", "of", "on"}
# Words that limit a claim. A rewrite that drops one makes the student sound bigger than the résumé does.
_QUALIFIERS = {
    "helped", "help", "helping", "assisted", "assist", "contributed", "contribute", "supported", "support",
    "participated", "shadowed", "team", "group", "co-led", "co-founded", "co-authored", "part", "partially",
    "learning", "learned", "coursework", "class", "course",
}


def _tokens(text):
    return re.findall(r"[a-z0-9][a-z0-9+#./%-]*[a-z0-9+#%]|[a-z0-9]", text.casefold())


def _alias_tokens(skills):
    allowed = set()
    for skill in skills:
        allowed.update(_tokens(skill))
        for form in SKILLS["aliases"].get(skill, []):
            allowed.update(_tokens(form))
    return allowed


def grounded(suggestion, items, confirmations):
    """True only if every claim in the edit traces to its cited sources."""
    by_id = {item["id"]: item for item in items}
    if any(source["line"] not in by_id or by_id[source["line"]]["text"] != source["text"] for source in suggestion["sources"]):
        return False
    if not suggestion["sources"]:
        return False
    if suggestion["kind"] == "move":
        ids = suggestion["order"]
        group = [item["id"] for item in items if item["entry"] is not None and item["section"] == suggestion["section"]]
        return sorted(ids) == sorted(group)
    original = by_id[suggestion["line"]]["text"]
    cited = " ".join([original, *(source["text"] for source in suggestion["sources"])])
    if suggestion["kind"] == "skills":
        return sorted(_parts(original)) == sorted(_parts(suggestion["after"]))
    skill = suggestion["skill"]
    line = by_id[suggestion["line"]]
    if suggestion["kind"] == "confirm":
        if confirmations.get(skill) != line["id"] or line["role"] != "bullet":
            return False
        if skill not in resume_facts([item["text"] for item in items])["named"] and skill not in find_skills(cited, True):
            return False
        base = re.sub(r"[.]$", "", original)
        return suggestion["after"].startswith(base) and (
            set(_tokens(suggestion["after"])) - set(_tokens(original)) <= set(_tokens(skill)) | _CONNECTORS
        )
    if suggestion["kind"] == "term":
        if skill not in find_skills(original, line["kind"] == "skills"):
            return False
        return set(_tokens(suggestion["after"])) - set(_tokens(original)) <= _alias_tokens([skill])
    if suggestion["kind"] == "reword":
        return _reword_grounded(original, suggestion, items, line)
    return False


def _reword_grounded(original, suggestion, items, line):
    """A model's rewrite of one bullet: same claims, only the bullet's own words plus named skills."""
    if line["role"] != "bullet" or len(suggestion["sources"]) != 1:
        return False
    named = resume_facts([item["text"] for item in items])["named"]
    skills = suggestion.get("skills") or []
    if any(skill not in named for skill in skills):
        return False
    before, after = set(_tokens(original)), set(_tokens(suggestion["after"]))
    if after - before - _alias_tokens(skills) - _REWORD_WORDS:
        return False
    if (before & _QUALIFIERS) - after:
        return False
    numbers = lambda text: sorted(re.findall(r"\d[\d,.]*%?", text))
    if numbers(original) != numbers(suggestion["after"]):
        return False
    return 0 < len(suggestion["after"]) <= len(original) + 40 and suggestion["after"] != original


def _parts(text):
    body = text.split(":", 1)[1] if ":" in text else text
    return [part.strip() for part in re.split(r"[,;|]", body) if part.strip()]


def _source(item):
    return {"line": item["id"], "text": item["text"]}


def _relevance(entry, wanted):
    found = set()
    for item in entry["items"]:
        found.update(find_skills(item["text"]))
        for skill in list(found):
            found.update(SKILLS["implies"].get(skill, []))
    return [skill for skill in wanted if skill in found]


def _move_suggestions(items, wanted):
    suggestions = []
    by_section = {}
    for entry in entries(items):
        by_section.setdefault(entry["section"], []).append(entry)
    for section, group in by_section.items():
        if len(group) < 2 or group[0]["kind"] != "projects":
            continue
        ranked = [(len(_relevance(entry, wanted)), -index, entry) for index, entry in enumerate(group)]
        count, position, best = max(ranked, key=lambda row: row[:2])
        if position == 0 or count == 0 or count <= ranked[0][0]:
            continue
        rest = [entry for entry in group if entry is not best]
        order = [item["id"] for entry in [best, *rest] for item in entry["items"]]
        suggestions.append({
            "id": f"move:{section}:{best['entry']}", "kind": "move", "section": section, "order": order,
            "title": f"Move “{best['title']}” to the top of your projects",
            "why": f"It shows {', '.join(_relevance(best, wanted)[:3])}, which this posting asks for.",
            "before": [entry["title"] for entry in group],
            "after": [entry["title"] for entry in [best, *rest]],
            "sources": [_source(best["items"][0])],
        })
    return suggestions


def _skill_order_suggestions(items, wanted):
    suggestions = []
    for item in items:
        if item["kind"] != "skills" or item["role"] == "section":
            continue
        parts = _parts(item["text"])
        if len(parts) < 3 or not re.search(r",", item["text"]):
            continue
        match = [part for part in parts if any(skill in wanted for skill in find_skills(part, True))]
        match.sort(key=lambda part: min(
            wanted.index(skill) for skill in find_skills(part, True) if skill in wanted
        ))
        rest = [part for part in parts if part not in match]
        prefix = f"{item['text'].split(':', 1)[0]}: " if ":" in item["text"] else ""
        after = prefix + ", ".join(match + rest)
        if not match or match + rest == parts or not rest:
            continue
        suggestions.append({
            "id": f"skills:{item['id']}", "kind": "skills", "line": item["id"], "skill": None,
            "title": "List the skills this posting asks for first",
            "why": f"The posting names {', '.join(match[:4])}.",
            "before": item["text"], "after": after, "sources": [_source(item)],
        })
    return suggestions


def _term_suggestions(items, wanted):
    suggestions = []
    for item in items:
        if item["role"] not in {"bullet", "text"} or item["kind"] not in {"experience", "projects", "skills"}:
            continue
        for skill, form in find_skills(item["text"], item["kind"] == "skills").items():
            if skill not in wanted or SKILLS["rename"].get(form.casefold()) != skill:
                continue
            after = item["text"].replace(form, skill, 1)
            suggestions.append({
                "id": f"term:{item['id']}:{skill}", "kind": "term", "line": item["id"], "skill": skill,
                "title": f"Use the posting’s name, “{skill}”",
                "why": f"Your résumé says “{form}”. This posting calls the same thing “{skill}”.",
                "before": item["text"], "after": after, "sources": [_source(item)],
            })
    return suggestions


def confirmation_questions(items, wanted):
    """Skills the student lists but never ties to a project. Only the student can say where."""
    facts = resume_facts([item["text"] for item in items])
    by_id = {item["id"]: item for item in items}
    choices = [
        {"line": bullet["id"], "title": entry["title"], "text": bullet["text"]}
        for entry in entries(items) for bullet in entry["bullets"]
    ]
    questions = []
    for skill in wanted:
        ids = facts["named"].get(skill, [])
        if not ids or not choices or any(by_id[i]["role"] in {"bullet", "heading"} for i in ids):
            continue
        questions.append({"skill": skill, "source": _source(by_id[ids[0]]), "choices": choices})
    return questions[:MAX_CONFIRMATIONS]


def _with_skill(text, skill):
    """Add ‘, using X’, or extend a list of tools the line already ends with."""
    base = re.sub(r"[.]$", "", text)
    stop = "." if text.endswith(".") else ""
    tail = re.search(r"\busing (.+)$", base)
    if tail and all(find_skills(part, True) for part in re.split(r", | and ", tail.group(1))):
        return f"{base} and {skill}{stop}"
    return f"{base}, using {skill}{stop}"


def _confirm_suggestions(items, wanted, confirmations):
    suggestions = []
    by_id = {item["id"]: item for item in items}
    for question in confirmation_questions(items, wanted):
        line = by_id.get(confirmations.get(question["skill"]))
        if line is None or line["role"] != "bullet":
            continue
        suggestions.append({
            "id": f"confirm:{question['skill']}:{line['id']}", "kind": "confirm", "line": line["id"],
            "skill": question["skill"], "title": f"Say you used {question['skill']}",
            "why": f"You told BrightSwipe you used {question['skill']} for this line.",
            "before": line["text"], "after": _with_skill(line["text"], question["skill"]),
            "sources": [_source(line), question["source"]],
        })
    return suggestions


def _reword_suggestions(items, wanted, rewrites):
    """Turn a model's proposed rewrites into suggestions. `grounded` decides which survive."""
    by_id = {item["id"]: item for item in items}
    named = resume_facts([item["text"] for item in items])["named"]
    suggestions = []
    for rewrite in rewrites or []:
        line = by_id.get(rewrite.get("line"))
        after = str(rewrite.get("after") or "")
        if line is None:
            continue
        bullet = BULLET.match(line["text"])
        after = (bullet.group() if bullet else "") + BULLET.sub("", after).strip()  # Match the line's own bullet mark.
        skills = [skill for skill in find_skills(after) if skill in wanted and skill in named]
        suggestions.append({
            "id": f"reword:{line['id']}", "kind": "reword", "line": line["id"], "skill": None, "skills": skills,
            "title": "Lead with what this posting asks for" + (f": {', '.join(skills[:2])}" if skills else ""),
            "why": "Reworded by AI from this line alone. BrightSwipe checked that it adds no new claim.",
            "before": line["text"], "after": after, "sources": [_source(line)],
        })
    return suggestions


def suggest(lines, job, confirmations=None, rewrites=None):
    """Return grounded suggestions for this role, strongest change first.

    `rewrites` are a model's proposed bullet rewrites; each is kept only if it passes `grounded`.
    """
    confirmations = confirmations or {}
    wanted = [*job["required"], *job["preferred"]]
    items = parse(lines)
    candidates = [
        *_move_suggestions(items, wanted), *_confirm_suggestions(items, wanted, confirmations),
        *_skill_order_suggestions(items, wanted), *_reword_suggestions(items, wanted, rewrites),
        *_term_suggestions(items, wanted),
    ]
    return [item for item in candidates if grounded(item, items, confirmations)]


def apply(lines, accepted, confirmations=None):
    """Return résumé items with the accepted edits. Ungrounded edits raise ValueError."""
    confirmations = confirmations or {}
    items = parse(lines)
    for suggestion in accepted:
        if not grounded(suggestion, items, confirmations):
            raise ValueError("An edit could not be traced to the résumé.")
    text = {item["id"]: item["text"] for item in items}
    # Later edits to the same line build on earlier ones; the skills reorder rewrites
    # the whole line, so it runs before wording edits.
    for suggestion in sorted(accepted, key=lambda item: {"skills": 0, "reword": 0, "term": 1, "confirm": 2, "move": 3}[item["kind"]]):
        if suggestion["kind"] in {"skills", "reword"}:
            text[suggestion["line"]] = suggestion["after"]
        elif suggestion["kind"] == "term":
            form = find_skills(suggestion["before"], True)[suggestion["skill"]]
            text[suggestion["line"]] = text[suggestion["line"]].replace(form, suggestion["skill"], 1)
        elif suggestion["kind"] == "confirm":
            text[suggestion["line"]] = _with_skill(text[suggestion["line"]], suggestion["skill"])
    # Check the combined result too, since each edit was checked on its own.
    for item in items:
        edits = [edit for edit in accepted if edit.get("line") == item["id"]]
        allowed = _alias_tokens(
            [edit["skill"] for edit in edits if edit.get("skill")] + [skill for edit in edits for skill in edit.get("skills") or []]
        ) | (_REWORD_WORDS if any(edit["kind"] == "reword" for edit in edits) else _CONNECTORS)
        if set(_tokens(text[item["id"]])) - set(_tokens(item["text"])) - (allowed if edits else set()):
            raise ValueError("The edited line could not be traced to the résumé.")
    order = [item["id"] for item in items]
    for suggestion in accepted:
        if suggestion["kind"] == "move":
            slots = [index for index, key in enumerate(order) if key in set(suggestion["order"])]
            for slot, key in zip(slots, suggestion["order"]):
                order[slot] = key
    by_id = {item["id"]: item for item in items}
    return [{**by_id[key], "text": text[key]} for key in order]


def tailored_file(resume, accepted, confirmations, employer, job):
    """Build the version tied to one application. The original is never changed."""
    items = apply(resume["lines"], accepted, confirmations)
    content, kept_layout = None, False
    if resume.get("name", "").lower().endswith(".docx") and resume.get("content"):
        content = edit_docx(resume["content"], parse(resume["lines"]), items)
        kept_layout = content is not None
    content = content or build_docx(items)
    stem = re.sub(r"[^A-Za-z0-9]+", "-", f"{resume['label']} {employer} {job['title']}").strip("-")
    return {
        "name": f"{stem[:80]}.docx", "label": f"{resume['label']}, tailored", "content": content,
        "sha256": digest(content), "job_id": job["id"], "edits": [item["title"] for item in accepted],
        "lines": [{"text": item["text"], "role": item["role"]} for item in items], "kept_layout": kept_layout,
    }
