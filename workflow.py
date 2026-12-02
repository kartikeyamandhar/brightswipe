"""Application preparation and approval for the local simulation."""

from copy import deepcopy


def question_signature(question):
    return question["text"], question["type"], tuple(question.get("choices", []))


def prepare_application(catalog, employer_id, job, profile, resume):
    answers = []
    for key, label in catalog["profile_fields"].items():
        answers.append(
            {
                "id": key,
                "text": label,
                "type": "text",
                "required": True,
                "value": profile["fields"][key],
                "source": "profile",
            }
        )

    for key in job["form"]:
        question = catalog["questions"][key]
        saved = [
            record for record in profile["answers"]
            if record["text"] == question["text"]
        ]
        match = next(
            (
                record for record in saved
                if question_signature(record) == question_signature(question)
            ),
            None,
        )
        value = match["value"] if match else None
        requires_confirmation = question.get("sensitive") == "Demographics"
        if requires_confirmation:
            reason = f"{question['sensitive']} requires your review."
        elif value:
            reason = None
        elif match:
            reason = "No saved answer"
        elif any(record["type"] == question["type"] for record in saved):
            reason = "Answer choices changed"
        elif saved:
            reason = "Response type changed"
        else:
            reason = "New or reworded question"

        answers.append(
            {
                **question,
                "id": key,
                "value": value,
                "source": "saved answer" if value else None,
                "reason": reason,
                "requires_confirmation": requires_confirmation,
                "confirmed": False,
            }
        )

    return {
        "employer_id": employer_id,
        "job_id": job["id"],
        "job_title": job["title"],
        "email": profile["fields"]["email"],
        "resume": deepcopy(resume),
        "answers": answers,
    }


def remaining_review(draft):
    return [
        answer["text"]
        for answer in draft["answers"]
        if (answer.get("required", True) and not str(answer["value"] or "").strip())
        or (answer.get("requires_confirmation") and not answer["confirmed"])
    ]


