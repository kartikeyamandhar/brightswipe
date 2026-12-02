"""Bullet rewording with Claude, behind the same grounding check as every other edit.

The model proposes rewrites of a few résumé bullets so they lead with what the posting asks
for. It never decides what reaches the student: `tailoring.grounded` blocks any rewrite that
adds a word or number the bullet doesn't already have (other than the posting's name for a
skill the résumé already shows), or drops a word that limits the claim, such as "helped".

It runs only when ANTHROPIC_API_KEY is set. Without it, tailoring stays rules-only.
"""

import json
from os import environ

from matching import BEHAVIORS, resume_facts
from resume import parse

PACKAGE = BEHAVIORS["packages"]["resume_tailoring"]
SETTINGS = PACKAGE["settings"]
MODEL = PACKAGE["model"]
PRICE = SETTINGS["price_per_million"]  # input, output in USD, for the cost guardrail
MAX_BULLETS = SETTINGS["max_rewrites"]

PROMPT = """You are helping a student tailor one résumé to one internship posting.

Rewrite up to {count} of the résumé bullets below so each one leads with work the posting cares about.

Rules. A separate program checks every rewrite and silently drops any that breaks one:
- Use only words that are already in that same bullet, spelled exactly as they are there. You may reorder them and drop filler words.
- You may also use these skill names exactly as written, and only these: {skills}
- You may add these small words: using, with, and, in, to, for, by, the, a, an, of, on.
- Keep every number exactly as it is. Add no new numbers, tools, results, team sizes or titles.
- Keep words that limit the claim, such as helped, assisted, contributed, supported, with, team.
- Leave a bullet out if it doesn't need a change. Return fewer rewrites rather than weaker ones.

Posting: {title}
What the posting asks for: {wanted}

Bullets (id: text):
{bullets}"""

SCHEMA = {
    "type": "object",
    "properties": {
        "rewrites": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"line": {"type": "integer"}, "after": {"type": "string"}},
                "required": ["line", "after"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["rewrites"],
    "additionalProperties": False,
}


def enabled():
    return bool(environ.get("ANTHROPIC_API_KEY"))


def request(lines, job):
    """The prompt for one résumé and role, and the skills a rewrite may name. None if nothing to ask."""
    items = parse(lines)
    wanted = [*job["required"], *job["preferred"]]
    named = resume_facts(lines)["named"]
    skills = [skill for skill in wanted if skill in named]
    bullets = [item for item in items if item["role"] == "bullet" and item["kind"] in {"experience", "projects"}]
    if not bullets or not wanted:
        return None, skills
    prompt = PROMPT.format(
        count=MAX_BULLETS, skills=", ".join(skills) or "(none)", title=job["title"], wanted=", ".join(wanted),
        bullets="\n".join(f"{item['id']}: {item['text']}" for item in bullets),
    )
    return prompt, skills


def cost(usage):
    """Dollars for one call, from the token counts the API returned."""
    return round(usage.input_tokens * PRICE[0] / 1e6 + usage.output_tokens * PRICE[1] / 1e6, 5)


def estimate(prompt_chars, output_tokens=SETTINGS["expected_output_tokens"]):
    """Planning estimate before a call: about four characters per token."""
    return round(prompt_chars / 4 * PRICE[0] / 1e6 + output_tokens * PRICE[1] / 1e6, 5)


def propose(lines, job, client=None):
    """Ask Claude for rewrites. Returns (rewrites, cost_usd). Rewrites are unchecked until tailoring.suggest.

    Raises RewordError when the call fails, so the caller can fall back to rules-only edits.
    """
    prompt, _ = request(lines, job)
    if prompt is None:
        return [], 0.0
    import anthropic

    client = client or anthropic.Anthropic(max_retries=1, timeout=45.0)
    try:
        response = client.beta.messages.create(
            model=MODEL, max_tokens=SETTINGS["max_tokens"],
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": SETTINGS["effort"], "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APIConnectionError as error:
        raise RewordError("connection") from error
    except anthropic.APIStatusError as error:
        raise RewordError(str(error.status_code)) from error
    spent = cost(response.usage)
    if response.stop_reason in {"refusal", "max_tokens"}:
        return [], spent
    text = next((block.text for block in response.content if block.type == "text"), "")
    try:
        rewrites = json.loads(text)["rewrites"]
    except (ValueError, KeyError, TypeError):
        return [], spent
    clean = [
        {"line": item["line"], "after": item["after"].strip()}
        for item in rewrites[:MAX_BULLETS]
        if isinstance(item, dict) and isinstance(item.get("line"), int) and isinstance(item.get("after"), str)
    ]
    return clean, spent


class RewordError(RuntimeError):
    pass
