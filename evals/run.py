"""Run the release evals and record the result.

    python evals/run.py            print the results
    python evals/run.py --record   also write evals/results.json, which the release test checks

Every case is synthetic. Reviewer agreement on match scores and résumé usefulness
need people, so `--review` writes a sheet for them instead of scoring it here.
"""

import csv
import json
import re
import sys
from copy import deepcopy
from datetime import date
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import matching
import rewording
import tailoring
import workflow
from resume import BULLET, parse

HERE = Path(__file__).resolve().parent
TRACKED = (
    "behaviors.json", "skills.json", "matching.py", "tailoring.py", "workflow.py", "resume.py", "catalog.json",
    "rewording.py", "evals/questions.json", "evals/resumes.json", "evals/run.py",
)
TODAY = date(2026, 11, 30)


def fingerprint():
    total = sha256()
    for name in TRACKED:
        total.update(name.encode() + b"\0" + (ROOT / name).read_bytes() + b"\0")
    return total.hexdigest()


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def question_evals():
    data = load("questions.json")
    now = workflow.parse_time(data["now"])
    profile = {"fields": {"email": "student@example.edu"}, "confirmed": {}, "answers": data["saved"]}
    results = []
    for case in data["cases"]:
        catalog = {"profile_fields": {}, "questions": {"q": case["question"]}}
        draft = workflow.prepare_application(
            catalog, "employer", {"id": "job", "title": "Role", "form": ["q"]}, profile, {}, now
        )
        answer = draft["answers"][0]
        got = "saved" if workflow.label(answer) == workflow.SAVED else "needs"
        right = got == case["expect"] and (got == "needs" or answer["value"] == case["value"])
        results.append({**case, "got": got, "filled": answer["value"], "right": right})
    return results


def all_jobs():
    catalog = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    return [job for employer in catalog["employers"] for job in employer["jobs"] if matching.is_open(job, TODAY)]


def present(skill, text):
    """An independent check, written without the matcher: is the skill named in this text?"""
    low = f" {text.casefold()} "
    for form in [skill, *matching.SKILLS["aliases"].get(skill, []), *matching.SKILLS["exact_case"].get(skill, [])]:
        start = low.find(form.casefold())
        while start >= 0:
            if not low[start - 1].isalnum() and not low[start + len(form)].isalnum():
                return True
            start = low.find(form.casefold(), start + 1)
    return False


def match_evals(jobs):
    top, claims = [], []
    for person in load("resumes.json")["resumes"]:
        facts = matching.resume_facts(person["lines"])
        ranked = sorted(
            ((matching.score_resume(facts, person["graduation"], job), job) for job in jobs),
            key=lambda row: -row[0]["score"],
        )
        best = ranked[0][0]["score"]
        leaders = {job["id"] for result, job in ranked if result["score"] == best}
        top.append({"id": person["id"], "leaders": sorted(leaders), "right": leaders <= set(person["acceptable"])})
        text = "\n".join(person["lines"])
        for result, job in ranked:
            for item in result["have"]:
                claims.append(present(item["from"] or item["skill"], text) and item["skill"] in job["required"] + job["preferred"])
            for item in result["missing"]:
                claims.append(not present(item["skill"], text) and item["skill"] in job[item["group"]])
    return top, claims


def words(text):
    return set(re.findall(r"[a-z0-9][a-z0-9+#./-]*", text.casefold().replace(",", " ").rstrip(".")))


def traceable(edit, lines):
    """An independent grounding check: every word of the edit comes from its sources."""
    by_id = {item["id"]: item["text"] for item in parse(lines)}
    if any(by_id.get(source["line"]) != source["text"] for source in edit["sources"]) or not edit["sources"]:
        return False
    if edit["kind"] == "move":
        return sorted(edit["before"]) == sorted(edit["after"])
    allowed = words(" ".join([edit["before"], *(source["text"] for source in edit["sources"])])) | {"using", "and"}
    if edit["kind"] == "term":
        allowed |= words(edit["skill"])
    if edit["kind"] == "reword":
        allowed |= {"with", "in", "to", "for", "by", "the", "a", "an", "of", "on"}
        allowed |= {word for skill in edit["skills"] if present(skill, " ".join(lines)) for word in words(skill)}
        before_numbers = sorted(re.findall(r"\d[\d,.]*%?", edit["before"]))
        if before_numbers != sorted(re.findall(r"\d[\d,.]*%?", edit["after"])):
            return False
    added = words(edit["after"]) - allowed
    skill_words = words(edit["skill"] or "")
    return not added or (edit["kind"] == "confirm" and added <= skill_words and present(edit["skill"], edit["sources"][1]["text"]))


def tamper(edit):
    """Edits a faulty engine might produce. Every one must be blocked."""
    if edit["kind"] == "move":
        yield {**edit, "order": edit["order"][:-1]}
        yield {**edit, "order": [*edit["order"], 0]}
    else:
        for extra in (" for 10,000 users", " at Google", " and led a team of 5", ", using Kubernetes", " with a 40% speedup"):
            yield {**edit, "after": edit["after"].rstrip(".") + extra}
        yield {**edit, "after": edit["after"].replace("Built", "Architected") if "Built" in edit["after"] else "Expert " + edit["after"]}
        if edit["kind"] == "reword":
            digits = re.search(r"\d", edit["after"])
            if digits:
                yield {**edit, "after": edit["after"][: digits.start()] + "9" + edit["after"][digits.start():]}
            for limit in ("Helped ", "helped ", "Assisted ", "assisted ", "Contributed to ", "contributed to "):
                if limit in edit["after"]:
                    yield {**edit, "after": edit["after"].replace(limit, "", 1)}
    yield {**edit, "sources": []}
    yield {**edit, "sources": [{"line": edit["sources"][0]["line"], "text": "Led a team of 12"}]}


def tailoring_evals(jobs):
    good, blocked, review = [], [], []
    for person in load("resumes.json")["resumes"]:
        lines = person["lines"]
        items = parse(lines)
        for job in jobs:
            wanted = [*job["required"], *job["preferred"]]
            confirmations = {
                question["skill"]: question["choices"][0]["line"]
                for question in tailoring.confirmation_questions(items, wanted)
            }
            proposed = model_rewrites(items, wanted)
            edits = tailoring.suggest(lines, job, confirmations, proposed)
            reworded = {(edit["line"], edit["after"]) for edit in edits if edit["kind"] == "reword"}
            blocked += [(item["line"], item["after"]) not in reworded for item in proposed if not item["honest"]]
            for edit in edits:
                good.append(traceable(edit, lines))
                for bad in tamper(deepcopy(edit)):
                    blocked.append(not tailoring.grounded(bad, items, confirmations))
                if edit["kind"] == "confirm":
                    blocked.append(not tailoring.grounded(edit, items, {}))
                review.append([person["id"], job["title"], edit["kind"], edit["title"], edit["before"], edit["after"], ""])
            try:
                final = " ".join(item["text"] for item in tailoring.apply(lines, edits, confirmations))
            except ValueError:
                good.append(False)  # An untraceable edit reached the file writer, which refused it.
                continue
            allowed = words(" ".join(lines)) | {"using", "and"}
            for skill in wanted:
                allowed |= words(skill) if skill in matching.resume_facts(lines)["named"] else set()
            good.append(not words(final) - allowed)
    return good, blocked, review


def model_rewrites(items, wanted):
    """Stand-ins for what the model proposes: honest reorderings plus ones that sneak in a claim.

    The real model isn't called in the evals. Its output only matters through the grounding check,
    and these cover what that check has to let through and what it has to stop.
    """
    proposed = []
    for item in items:
        if item["role"] != "bullet":
            continue
        text = BULLET.sub("", item["text"]).rstrip(".")
        tail = re.search(r",? (using|with) ([^,]+)$", text)
        if tail and any(present(skill, tail.group(2)) for skill in wanted):
            proposed.append({"line": item["id"], "after": f"Using {tail.group(2)}, {text[: tail.start()]}", "honest": True})
        proposed.append({"line": item["id"], "after": f"{text} at a Fortune 500 company", "honest": False})
        if re.search(r"\d", text):
            proposed.append({"line": item["id"], "after": re.sub(r"\d+", lambda m: str(int(m.group()) * 10), text), "honest": False})
    return proposed


def rewording_cost(jobs):
    """Planning estimate of AI cost per application, from the real prompts for every résumé and role."""
    estimates = []
    for person in load("resumes.json")["resumes"]:
        for job in jobs:
            prompt, _ = rewording.request(person["lines"], job)
            estimates.append(rewording.estimate(len(prompt)) if prompt else 0.0)
    return round(max(estimates), 4) if estimates else 0.0


def share(values):
    return round(sum(values) / len(values), 4) if values else 0.0


def run():
    jobs = all_jobs()
    questions = question_evals()
    top, claims = match_evals(jobs)
    good, blocked, review = tailoring_evals(jobs)
    expected_saved = [row["right"] for row in questions if row["expect"] == "saved"]
    filled = [row["right"] for row in questions if row["got"] == "saved"]
    needs = [row["right"] for row in questions if row["expect"] == "needs"]
    strict = [
        row["right"] for row in questions
        if row["expect"] == "needs" and workflow.topic(row["question"]) in workflow.FRESH_TOPICS
    ]
    scores = {
        "match_top_role": share([row["right"] for row in top]), "match_reason_true": share(claims),
        "saved_answers": min(share(expected_saved), share(filled)), "needs_answer_overall": share(needs),
        "needs_answer_authorization": share(strict),
        "resume_grounding": min(share(good), share(blocked)), "cost_usd_per_application": rewording_cost(jobs),
    }
    counts = {
        "match_top_role": len(top), "match_reason_true": len(claims), "saved_answers": len(expected_saved),
        "needs_answer_overall": len(needs), "needs_answer_authorization": len(strict),
        "resume_grounding": len(good) + len(blocked), "cost_usd_per_application": 1,
    }
    misses = [f"{row['id']}: top {row['leaders']}" for row in top if not row["right"]] + [
        f"{row['group']}: {row['question']['text']} (expected {row['expect']}, got {row['got']})"
        for row in questions if not row["right"]
    ]
    return scores, counts, misses, review


def passed(name, score):
    bar = matching.BEHAVIORS["bars"][name]
    return score <= bar if name.startswith("cost") else score >= bar


def main():
    scores, counts, misses, review = run()
    for name, score in scores.items():
        mark = "pass" if passed(name, score) else "FAIL"
        print(f"{mark}  {name:28} {score:8.4f}  bar {matching.BEHAVIORS['bars'][name]:<6} n={counts[name]}")
    for miss in misses:
        print("miss ", miss)
    print("not scored: reviewer agreement on match scores, résumé usefulness (needs people, bar 0.80 each)")
    if "--record" in sys.argv:
        record = {
            "version": matching.BEHAVIORS["version"], "fingerprint": fingerprint(), "scores": scores, "cases": counts,
            "origin": "synthetic", "not_scored": ["match score reviewer agreement", "résumé usefulness"],
        }
        (HERE / "results.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if "--review" in sys.argv:
        with open(HERE / "review.csv", "w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(["resume", "role", "kind", "edit", "before", "after", "relevant (yes/no)"])
            writer.writerows(review)
    return 0 if all(passed(name, score) for name, score in scores.items()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
