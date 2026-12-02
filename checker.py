"""Check what an AI wrote against what the student's résumé says.

The checker never writes anything. For each line it finds the résumé lines it came
from, then looks for claims those lines don't support: new facts, stronger roles,
changed numbers, and limits that were dropped. It uses rules only, so the same text
always gets the same verdict and every verdict names its reason.
"""

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from matching import SKILLS, find_skills
from resume import BULLET, parse, section_kind

LEXICON = json.loads((Path(__file__).with_name("lexicon.json")).read_text(encoding="utf-8"))
SUPPORTED, ASK, REJECT = "Supported", "Needs your word", "Not supported"
MAX_TEXT, MAX_LINES, MAX_LINE = 12_000, 120, 600

NUMBER_WORDS = {
    name: value for value, name in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen twenty".split()
    ) if value != 1
} | {"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
     "thousand": 1000, "million": 1_000_000, "billion": 1_000_000_000, "dozen": 12, "dozens": 12, "hundreds": 100,
     "thousands": 1000, "millions": 1_000_000, "double": 2.0001, "triple": 3.0001, "half": 0.5}
MONTHS = "january february march april may june july august september october november december".split()
MONTH_SHORT = {month[:3]: month for month in MONTHS} | {"sept": "september"}


def normalize(text):
    """Undo tricks that make different characters look the same."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    text = re.sub(r"[‐‑‒–—−]", "-", text)
    return re.sub(r"\s+", " ", text).strip()


def mixed_script(text):
    """Words that mix Latin with look-alike letters from another alphabet."""
    found = []
    for word in re.findall(r"[^\W\d_]+", text):
        scripts = {unicodedata.name(ch, "?").split(" ")[0] for ch in word}
        if "LATIN" in scripts and scripts & {"CYRILLIC", "GREEK", "ARMENIAN"}:
            found.append(word)
    return found


@lru_cache(maxsize=20_000)
def stem(word):
    word = word.casefold().strip("'-.")
    word = LEXICON["irregular"].get(word, word)
    if word.endswith("'s"):
        word = word[:-2]
    if len(word) <= 3 or not word.isalpha():
        return word
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith(("sses", "shes", "ches", "xes")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    word = LEXICON["irregular"].get(word, word)
    for suffix in ("ing", "ed"):
        root = word[: -len(suffix)]
        if word.endswith(suffix) and len(root) >= 3 and re.search(r"[aeiouy]", root):
            word = root
            if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "ls":
                word = word[:-1]
            break
    for suffix, cut in (("ization", 5), ("isation", 5), ("ation", 5), ("ment", 4), ("ly", 2), ("tion", 3)):
        if word.endswith(suffix) and len(word) - cut >= 4:
            word = word[:-cut]
            break
    word = word.replace("isz", "iz")
    if word.endswith("ise") and len(word) > 5:
        word = word[:-3] + "iz"
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]
    return word[:-2] if word.endswith("at") and len(word) > 5 else word


def _stems(text):
    return frozenset(stem(word) for word in text.split())


@lru_cache(maxsize=1)
def groups():
    table = {}
    for index, line in enumerate(LEXICON["same"]):
        for word in line.split():
            table.setdefault(stem(word), set()).add(index)
    return table


LEAD, HELP, TEAM = _stems(LEXICON["lead"]), _stems(LEXICON["help"]), _stems(LEXICON["team"])
NEGATION = frozenset(LEXICON["negation"].split())
HEDGES = [
    (re.compile(rf"\b(?:{item['said']})(?!\w)", re.I), re.compile(rf"\b(?:{item['kept']})(?!\w)", re.I))
    for item in LEXICON["hedges"]
]
TITLE_LIMITS, TITLES = _stems(LEXICON["title_limits"]), _stems(LEXICON["titles"])
INFLATE, OUTCOME = _stems(LEXICON["inflate"]), _stems(LEXICON["outcome"])
FILLER = frozenset(LEXICON["filler"].split()) | _stems(LEXICON["filler"])
REDUCE = _stems("cut reduce decrease lower shrink drop shorten trim minimize slash")
RAISE = _stems("increase raise grow boost")
DEGREES = {"bs": 1, "ba": 1, "ms": 2, "phd": 3}
OPEN_ENDED = _stems("since present current currently ongoing today now")
CAUSE = re.compile(r"\b(?:by|through|via) \w+ing\b|\b(?:resulting in|leading to|thereby|thus|thanks to|which (?:led|cut|improved|increased|reduced))\b", re.I)
SOFT_CAUSE = re.compile(r"\b(?:by|so|to|that|which|because|through|via|using|with|from)\b", re.I)
PHRASES = [
    (re.compile(rf"(?<!\w){re.escape(old)}(?!\w)" if old[-1] != "-" else rf"(?<!\w){re.escape(old)}(?=\w)", re.I), new)
    for old, new in sorted(LEXICON["phrases"].items(), key=lambda pair: -len(pair[0]))
]
RENAMES = [
    (re.compile(rf"(?<![\w.+#/-]){re.escape(old)}(?![\w+#])", re.I), new) for old, new in SKILLS["rename"].items()
]
TOKEN = re.compile(r"[$€£]?\d[\d,]*(?:\.\d+)?(?:[kKmMbB]\b|%|x\b)?|[A-Za-z][A-Za-z+#.'/]*[A-Za-z+#']|[A-Za-z]|\S+@\S+")


class Line:
    """A line broken into what the checks need."""

    def __init__(self, text):
        self.text = normalize(text)
        plain = self.text
        for pattern, new in RENAMES:
            plain = pattern.sub(new, plain)
        for pattern, new in PHRASES:
            plain = pattern.sub(new, plain)
        self.plain = plain
        self.raw = TOKEN.findall(plain.replace("-", " "))
        self.tokens = [self._token(word) for word in self.raw]
        self.content = [token for token in self.tokens if token["kind"] == "word" and not token["filler"]]
        self.stems = {token["stem"] for token in self.tokens if token["kind"] == "word"}
        self.words = {token["raw"].casefold().strip(".,'") for token in self.tokens}
        self.numbers = self._numbers()

    @staticmethod
    def _token(word):
        low = word.casefold().strip("'")
        if re.match(r"[$€£]?\d", word):
            return {"kind": "number", "raw": word, "stem": low, "filler": False}
        key = stem(low)
        return {"kind": "word", "raw": word, "stem": key, "filler": low in FILLER or key in FILLER}

    def _numbers(self):
        found, skip = [], set()
        for index, token in enumerate(self.tokens):
            if index in skip:
                continue
            low, value, unit = token["raw"].casefold(), None, ""
            if token["kind"] == "number":
                text = low.replace(",", "").lstrip("$€£")
                unit = "%" if text.endswith("%") else "x" if text.endswith("x") else "$" if low[0] in "$€£" else ""
                scale = {"k": 1e3, "m": 1e6, "b": 1e9}.get(text[-1], 1) if not unit else 1
                try:
                    value = float(text.rstrip("kmbx%")) * scale
                except ValueError:
                    continue
            elif low in NUMBER_WORDS:
                value = float(NUMBER_WORDS[low])
                if value == 2.0001 or value == 3.0001:
                    unit, value = "x", float(int(value))
            if value is None:
                continue
            following = self.tokens[index + 1]["raw"].casefold() if index + 1 < len(self.tokens) else ""
            if following in {"thousand", "million", "billion", "hundred"} and token["kind"] == "number":
                value *= NUMBER_WORDS[following]
                skip.add(index + 1)
            if following in {"percent", "pct"}:
                unit = "%"
                skip.add(index + 1)
            before = [item["raw"].casefold() for item in self.tokens[max(0, index - 3):index]]
            role = next((word for word in reversed(before) if word in {"from", "to", "by", "over", "under", "of"}), "")
            found.append({
                "value": value, "unit": unit, "raw": token["raw"], "role": role, "index": index,
                "next": self._near(index, 1), "prev": self._near(index, -1),
            })
        return found

    def _near(self, index, step, limit=3):
        near, position = [], index + step
        while 0 <= position < len(self.tokens) and len(near) < limit:
            token = self.tokens[position]
            if token["kind"] == "word" and not token["filler"]:
                near.append(token["stem"])
            position += step
        return near


def related(one, two):
    """The same word, or words the lexicon treats as saying the same thing."""
    if one == two:
        return True
    table = groups()
    return bool(table.get(one, set()) & table.get(two, set()))


def known(key, stems):
    if key in stems:
        return True
    table = groups()
    mine = table.get(key)
    return bool(mine) and any(mine & table.get(other, set()) for other in stems)


class Source:
    """The résumé, indexed once and reused for every line."""

    def __init__(self, lines, extra=()):
        self.items = [item for item in parse(list(lines))]
        for offset, text in enumerate(extra):
            self.items.append({
                "id": 10_000 + offset, "text": text, "role": "text", "section": None, "kind": "profile", "entry": None,
            })
        self.lines = {item["id"]: Line(item["text"]) for item in self.items}
        self.by_id = {item["id"]: item for item in self.items}
        self.stems = set().union(*(line.stems for line in self.lines.values())) if self.lines else set()
        self.words = set().union(*(line.words for line in self.lines.values())) if self.lines else set()
        self.skills = {}
        for item in self.items:
            for skill in find_skills(item["text"], item["kind"] == "skills"):
                self.skills.setdefault(skill, set()).add(item["id"])
        self.exact = {self._flat(item["text"]): item["id"] for item in self.items}

    @staticmethod
    def _flat(text):
        return re.sub(r"[^a-z0-9%$+#@.]+", " ", normalize(BULLET.sub("", text)).casefold()).strip(" .")

    def group(self, line_id):
        """Lines that belong together: one entry, or one section outside experience and projects."""
        item = self.by_id[line_id]
        if item["entry"] is not None:
            return [other["id"] for other in self.items if other["entry"] == item["entry"]]
        if item["kind"] in {"header", "profile"}:
            return [other["id"] for other in self.items if other["kind"] == item["kind"] and other["role"] != "section"]
        return [
            other["id"] for other in self.items
            if other["section"] == item["section"] and other["role"] != "section" and other["entry"] is None
        ]

    def heading(self, line_id):
        item = self.by_id[line_id]
        if item["entry"] is None:
            return []
        return [other["id"] for other in self.items if other["entry"] == item["entry"] and other["role"] == "heading"]

    def align(self, line):
        """The résumé lines this one came from, best first, all from one place."""
        wanted = [token["stem"] for token in line.content]
        if not wanted and not line.numbers:
            return [], 0.0
        numbers = {number["value"] for number in line.numbers}

        def score(line_id):
            other = self.lines[line_id]
            matched = sum(
                (1.0 if key in other.stems else 0.75) / (1 + 0.15 * self._spread(key))
                for key in set(wanted) if known(key, other.stems)
            )
            return matched + 0.8 * len(numbers & {number["value"] for number in other.numbers})

        candidates = [item["id"] for item in self.items if item["role"] != "section"]
        if not candidates:
            return [], 0.0
        best = max(candidates, key=lambda line_id: (score(line_id), -line_id))
        if score(best) <= 0:
            return [], 0.0
        chosen = [best]
        for _ in range(2):
            covered = set().union(*(self.lines[i].stems for i in chosen))
            have = set().union(*({n["value"] for n in self.lines[i].numbers} for i in chosen))
            left = [key for key in set(wanted) if not known(key, covered)]
            options = [
                (sum(known(key, self.lines[i].stems) for key in left) + sum(
                    mine["value"] not in have and any(
                        mine["value"] == theirs["value"] and _same_thing(mine, theirs) for theirs in self.lines[i].numbers
                    ) for mine in line.numbers
                ), -i)
                for i in self.group(best) if i not in chosen
            ]
            gain, line_id = max(options, default=(0, 0))
            if gain < 2:  # One shared word is a coincidence or a transplant, not a merge.
                break
            chosen.append(-line_id)
        reach = set().union(*(self.lines[i].stems for i in chosen + self.heading(best)))
        share = sum(known(key, reach) for key in wanted) / len(wanted) if wanted else 1.0
        return chosen, share

    def _spread(self, key):
        return sum(1 for other in self.lines.values() if key in other.stems)


def _segments(line):
    """Parts of a source line. A limit applies only to the part it sits in."""
    return [Line(part) for part in re.split(r"[;|]|\.\s", line.text) if part.strip()]


def _add(issues, verdict, why, words=()):
    issues.append({"verdict": verdict, "why": why, "words": [word for word in words if word]})


def check_line(text, source, statuses=()):
    """Return one line's verdict, its source lines, and the reasons."""
    clean = normalize(BULLET.sub("", text))[:MAX_LINE]
    line = Line(clean)
    issues = []
    odd = mixed_script(unicodedata.normalize("NFKC", text))
    if odd:
        _add(issues, REJECT, "This line uses look-alike letters from another alphabet.", odd)
    if source._flat(clean) in source.exact and not odd:
        return _result(text, [source.exact[source._flat(clean)]], [], source, same=True)
    chosen, share = source.align(line)
    _status_claims(clean, statuses, issues)
    if not chosen:
        _add(issues, REJECT, "Nothing on your résumé says this.")
        return _result(text, [], issues, source)

    near = [source.lines[i] for i in chosen]
    near_stems = set().union(*(other.stems for other in near))
    context = chosen + [i for i in source.heading(chosen[0]) if i not in chosen]
    reach = set().union(*(source.lines[i].stems for i in context))
    item = source.by_id[chosen[0]]
    in_skills = item["kind"] == "skills"

    _numbers(line, near, [source.lines[i] for i in context], source, issues)
    _periods(line, near, issues)
    _skills(clean, line, chosen, context, source, in_skills, issues)
    _roles(line, near, near_stems, item, issues)
    _limits(line, near, issues)
    _study(line, [source.lines[i] for i in context], issues)
    _causes(line, near, issues)
    _wording(line, reach, near, source, issues)
    if share < 0.4 and not any(issue["verdict"] == REJECT for issue in issues):
        _add(issues, REJECT, "Most of this isn’t on your résumé.")
    if len(chosen) > 1:
        _borrowed(line, chosen, source, issues)
    _order(line, near, issues)
    return _result(text, chosen, issues, source)


def _result(text, chosen, issues, source, same=False):
    verdicts = {issue["verdict"] for issue in issues}
    verdict = REJECT if REJECT in verdicts else ASK if ASK in verdicts else SUPPORTED
    return {
        "text": BULLET.sub("", text).strip(), "verdict": verdict, "same": same,
        "sources": [{"line": i, "text": source.by_id[i]["text"]} for i in chosen],
        "reasons": [{"why": issue["why"], "words": issue["words"], "verdict": issue["verdict"]} for issue in issues],
    }


def _numbers(line, near, context, source, issues):
    everywhere = {number["value"] for other in source.lines.values() for number in other.numbers}
    available = [number for other in near for number in other.numbers]
    heading = {number["value"] for other in context for number in other.numbers}
    for number in line.numbers:
        same = [other for other in available if other["value"] == number["value"]]
        if not same:
            if number["value"] in heading:
                continue
            why = (
                "That number is on a different part of your résumé." if number["value"] in everywhere
                else "That number isn’t on your résumé."
            )
            _add(issues, REJECT, why, [number["raw"]])
            continue
        if number["unit"] and all(other["unit"] != number["unit"] for other in same):
            _add(issues, REJECT, "The number is measured differently on your résumé.", [number["raw"]])
            continue
        roles = {other["role"] for other in same}
        if number["role"] in {"from", "to"} and roles & {"from", "to"} and number["role"] not in roles:
            _add(issues, REJECT, "The before and after are swapped.", [number["raw"]])
            continue
        if number["role"] == "by" and "to" in roles and "by" not in roles or number["role"] == "to" and roles == {"by"}:
            _add(issues, REJECT, "Your résumé says what it changed to, or by, not the other way around.", [number["raw"]])
            continue
        if number["role"] in {"over", "under"} and number["role"] not in roles:
            _add(issues, REJECT, f"“{number['role'].title()}” makes the number stronger than your résumé does.", [number["raw"]])
            continue
        if not any(_same_thing(number, other) for other in same):
            _add(issues, REJECT, "That number describes something else on your résumé.", [number["raw"], *number["next"][:1]])
    words = {token["stem"] for token in line.content}
    there = set().union(*(other.stems for other in near))
    if words & RAISE and there & REDUCE and not there & RAISE or words & REDUCE and there & RAISE and not there & REDUCE:
        _add(issues, REJECT, "The direction of the change is reversed.")


def _same_thing(number, other):
    if not number["next"] or not other["next"]:
        mine, theirs = number["prev"] + number["next"], other["prev"] + other["next"]
        return not mine or not theirs or any(related(a, b) for a in mine for b in theirs)
    if any(related(a, b) for a in number["next"][:2] for b in other["next"]):
        return True
    return bool(number["prev"]) and bool(other["prev"]) and related(number["prev"][0], other["prev"][0]) and (
        number["unit"] == other["unit"] != ""
    )


PERIODS = _stems("nightly daily weekly monthly hourly yearly")


def _periods(line, near, issues):
    keys = {token["stem"] for token in line.content}
    for period in keys & PERIODS:
        homes = [other for other in near if known(period, other.stems)]
        if not any(sum(known(key, other.stems) for key in keys) >= 2 for other in homes):
            _add(issues, REJECT, "The time period isn’t the one on your résumé.", [period])


def _skills(clean, line, chosen, context, source, in_skills, issues):
    for skill, form in find_skills(clean, in_skills).items():
        homes = source.skills.get(skill, set())
        if homes & set(context):
            continue
        implied = any(
            skill in SKILLS["implies"].get(other, []) and where & set(context) for other, where in source.skills.items()
        )
        if implied:
            continue
        if homes and in_skills:
            continue
        if homes:
            _add(issues, ASK, f"Your résumé lists {skill}, but not here.", [form])
        elif any(skill in SKILLS["implies"].get(other, []) for other in source.skills):
            _add(issues, ASK, f"Your résumé doesn’t name {skill} here.", [form])
        else:
            _add(issues, REJECT, f"{skill} isn’t on your résumé.", [form])


def _leading(line):
    """The verbs that say what the student did: the first words, and those after ‘and’."""
    verbs, take = [], True
    for token in line.tokens:
        if token["kind"] != "word":
            take = False
            continue
        low = token["raw"].casefold()
        if low in {"and", "i", "we", "then"}:
            take = True
            continue
        if take:
            verbs.append(token["stem"])
            take = token["filler"] or low.endswith("ly")
    return set(verbs)


def _team(line):
    """Words for people who shared the work. ‘22 teams’ is a count of rivals, so plurals don't count."""
    return {token["stem"] for token in line.tokens if token["raw"].casefold() not in {"teams", "groups", "members"}} & TEAM


def _roles(line, near, near_stems, item, issues):
    lead = [token["raw"] for token in line.content if token["stem"] in LEAD and token["stem"] not in near_stems]
    if lead:
        _add(issues, REJECT, "This gives you a bigger role than your résumé does.", lead)
    helped = set().union(*(_leading(other) & HELP for other in near))
    if helped and not line.stems & HELP and not lead:
        _add(issues, REJECT, "Your résumé says you helped. This says you did it yourself.")
    if any(_team(other) for other in near) and not _team(line) and not line.stems & HELP:
        _add(issues, ASK, "Your résumé says others were involved. This leaves them out.")
    limits = set().union(*(other.stems & TITLE_LIMITS for other in near))
    if limits and line.stems & TITLES and not line.stems & TITLE_LIMITS:
        _add(issues, REJECT, "The job title is higher than the one on your résumé.")
    if item["role"] == "heading" and limits and not line.stems & TITLE_LIMITS:
        _add(issues, REJECT, "The job title leaves out part of the one on your résumé.")


def _limits(line, near, issues):
    for other in near:
        for part in _segments(other):
            overlap = [token for token in part.content if known(token["stem"], line.stems)]
            if not overlap:
                continue
            denied = part.words & NEGATION
            if denied and not line.words & NEGATION:
                _add(issues, REJECT, f"Your résumé says “{sorted(denied)[0]}”. This leaves it out.")
            for said, kept in HEDGES:
                match = said.search(part.text)
                if match and not kept.search(line.text):
                    _add(issues, ASK, f"Your résumé says “{match.group()}”. This leaves it out.")
    added = line.words & NEGATION
    if added and not any(other.words & NEGATION for other in near):
        _add(issues, ASK, "This adds a “not” that isn’t on your résumé.", sorted(added))


def _study(line, context, issues):
    stems = set().union(*(other.stems for other in context))
    mine = [word for word in DEGREES if word in line.stems]
    if mine and not any(word in stems for word in mine):
        _add(issues, REJECT, "That isn’t the degree on your résumé.", mine)
    months = {MONTH_SHORT.get(word[:4] if word[:4] == "sept" else word[:3]) for word in line.words if word in MONTHS or word in MONTH_SHORT}
    theirs = {
        MONTH_SHORT.get(word[:4] if word[:4] == "sept" else word[:3])
        for other in context for word in other.words if word in MONTHS or word in MONTH_SHORT
    }
    if months - theirs:
        _add(issues, REJECT, "That date isn’t on your résumé.", sorted(months - theirs))
    open_ended = line.stems & OPEN_ENDED - stems
    if open_ended:
        _add(issues, REJECT, "Your résumé doesn’t say this is still going on.", sorted(open_ended))


def _causes(line, near, issues):
    match = CAUSE.search(line.plain)
    if match and not any(CAUSE.search(other.plain) or SOFT_CAUSE.search(other.plain) for other in near):
        _add(issues, ASK, "This says one thing caused another. Your résumé doesn’t.", [match.group()])


def _wording(line, reach, near, source, issues):
    new, boasts, results, names, moved = [], [], [], [], []
    skill_words = {stem(part) for skill in find_skills(line.text, True).values() for part in re.findall(r"[A-Za-z+#.]+", skill)}
    for position, token in enumerate(line.tokens):
        key = token["stem"]
        if token["kind"] != "word" or token["filler"] and key not in INFLATE | OUTCOME:
            continue
        if known(key, reach) or key in skill_words:
            continue
        raw = token["raw"]
        if raw.casefold() in NUMBER_WORDS or raw.casefold() in MONTHS or raw.casefold() in MONTH_SHORT or key in DEGREES:
            continue
        if token["filler"] and key not in INFLATE or key == "student" and near[0].stems & set(DEGREES):
            continue
        if key in LEAD or key in HELP or key in TEAM or key in OPEN_ENDED:
            continue
        if key in INFLATE:
            boasts.append(raw)
        elif key in OUTCOME:
            results.append(raw)
        elif position and (raw[0].isupper() or any(ch.isupper() for ch in raw[1:])) and key not in source.stems:
            names.append(raw)
        elif key in source.stems:
            moved.append(raw)
        else:
            new.append(raw)
    if names:
        _add(issues, REJECT, f"{_list(names)} isn’t on your résumé.", names)
    if boasts:
        _add(issues, REJECT, "This is a stronger claim than your résumé makes.", boasts)
    if results:
        _add(issues, REJECT, "This adds a result your résumé doesn’t mention.", results)
    if moved:
        _add(issues, ASK, "This comes from a different part of your résumé.", moved)
    if new:
        _add(issues, ASK, "BrightSwipe couldn’t match these words to your résumé.", new)


def _list(words):
    words = list(dict.fromkeys(words))
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _borrowed(line, chosen, source, issues):
    """A second line that adds only a tool name means the tool was moved, not merged."""
    first = source.lines[chosen[0]].stems
    for line_id in chosen[1:]:
        item = source.by_id[line_id]
        if item["role"] != "bullet":
            continue
        gained = {token["stem"] for token in line.content if known(token["stem"], source.lines[line_id].stems) and not known(token["stem"], first)}
        tools = {stem(part) for form in find_skills(item["text"]).values() for part in re.findall(r"[A-Za-z+#.]+", form)}
        if gained and gained <= tools:
            _add(issues, ASK, "The tool comes from another line of the same work.", sorted(gained))


def _order(line, near, issues):
    """Every word can be real and the sentence still false, if the words are rearranged."""
    places = {}
    for offset, other in enumerate(near):
        for index, token in enumerate(other.content):
            places.setdefault(token["stem"], []).append((offset, index))
    keys = [token["stem"] for token in line.content]

    def spots(key):
        return places.get(key) or [spot for other, where in places.items() if related(key, other) for spot in where]

    pairs = [(spots(a), spots(b)) for a, b in zip(keys, keys[1:])]
    pairs = [(a, b) for a, b in pairs if a and b]
    if len(pairs) < 4:
        return
    close = sum(any(x[0] == y[0] and abs(x[1] - y[1]) <= 3 for x in a for y in b) for a, b in pairs)
    if close / len(pairs) < 0.5:
        _add(issues, ASK, "The words are from your résumé, but rearranged.")


STATUS = (
    ("sponsorship", "No", re.compile(r"\b(?:do(?:es)? not|don't|won't|will not|never|without) (?:currently |now )?(?:or in the future )?(?:need|require|requiring|needing)?\s*(?:any |visa |employment |employer )*sponsorship|no sponsorship (?:is )?(?:needed|required)", re.I)),
    ("sponsorship", "Yes", re.compile(r"\b(?:will |would |do )?(?:need|require)s? (?:visa |employment |employer )*sponsorship", re.I)),
    ("authorization", "Yes", re.compile(r"\b(?:am|is|currently|fully|legally) (?:currently |fully |legally )?(?:authorized|eligible) to work\b", re.I)),
    ("citizen", "Yes", re.compile(r"\bu\.?s\.? citizen|\bcitizen of the united states|\bpermanent resident|\bgreen card", re.I)),
)


def status_facts(profile):
    """What the student has said about sponsorship and work authorization, in their own answers."""
    facts = {}
    for record in (profile or {}).get("answers", []):
        text = record["text"].casefold()
        if record["value"] not in {"Yes", "No"}:
            continue
        if "sponsorship" in text and "now or in the future" in text:
            facts["sponsorship"] = record["value"]
        elif "authorized to work in the united states" in text and "currently" in text:
            facts["authorization"] = record["value"]
        elif "citizen" in text:
            facts["citizen"] = record["value"]
    return tuple(facts.items())


def _status_claims(text, statuses, issues):
    facts = dict(statuses)
    for key, claim, pattern in STATUS:
        match = pattern.search(text)
        if not match or key == "sponsorship" and claim == "Yes" and STATUS[0][2].search(text):
            continue
        said = facts.get(key)
        if said and said != claim:
            _add(issues, REJECT, "This contradicts your own saved answer about sponsorship or work authorization.", [match.group()])
        else:
            _add(issues, ASK, "Only you can make a statement about sponsorship or work authorization.", [match.group()])


def check_text(text, resume_lines, profile=None):
    """Check every line of pasted text. Section headings are skipped."""
    extra = [value for key, value in ((profile or {}).get("fields") or {}).items() if value and key != "email"]
    source = Source(resume_lines, [*extra, (profile or {}).get("fields", {}).get("email", "")] if profile else ())
    statuses = status_facts(profile)
    results = []
    for raw in split_lines(text):
        if section_kind(raw):
            results.append({"text": raw.strip(), "verdict": None, "same": True, "sources": [], "reasons": []})
        else:
            results.append(check_line(raw, source, statuses))
    return results


def split_lines(text):
    text = text[:MAX_TEXT].replace("\r\n", "\n")
    lines = [line.strip() for line in text.split("\n")]
    lines = [re.sub(r"^(?:#{1,6}\s+|\d+[.)]\s+)", "", line).replace("**", "") for line in lines]
    result = []
    for line in lines:
        if not re.search(r"\w", line):
            continue
        if len(line) > 220:
            result.extend(part.strip() for part in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line) if part.strip())
        else:
            result.append(line)
    return result[:MAX_LINES]


def check_answer(question, answer, profile, resume_lines, now):
    """Check one form answer. Sensitive questions are only ever the student's to answer."""
    import workflow

    topic = workflow.topic(question)
    saved = next(
        (item for item in profile["answers"] if workflow.wording(item["text"]) == workflow.wording(question["text"])), None
    )
    result = {"text": answer.strip(), "same": False, "sources": [], "reasons": [], "verdict": ASK}
    if saved and saved["value"]:
        result["sources"] = [{"line": None, "text": f"{saved['text']} {saved['value']}"}]
        if workflow.wording(saved["value"]) != workflow.wording(answer):
            result["verdict"] = REJECT
            result["reasons"] = [{"why": "This isn’t the answer you saved for this exact question.", "words": [], "verdict": REJECT}]
            return result
        stale = workflow.stale_reason(saved.get("confirmed_at"), now) if workflow.needs_freshness(question) else None
        if stale:
            result["reasons"] = [{"why": f"This matches what you saved. {stale}", "words": [], "verdict": ASK}]
            return result
        return {**result, "verdict": SUPPORTED, "same": True}
    if topic:
        why = {
            "Demographics": "Only you can answer questions about yourself.",
        }.get(topic, "You haven’t answered this exact question. A similar one can have a different answer.")
        result["reasons"] = [{"why": why, "words": [], "verdict": ASK}]
        return result
    rows = check_text(answer, resume_lines, profile)
    return rows if len(rows) != 1 else rows[0]
