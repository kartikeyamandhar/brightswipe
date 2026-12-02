import io
import zipfile
from datetime import date

import pytest

import matching
import tailoring
from resume import MAX_XML_BYTES, ResumeError, build_docx, contact, parse, parse_month, read_lines


def docx(xml):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
    return out.getvalue()


def test_pdf_docx_and_txt_read_the_same_lines(backend):
    text = "\n".join(backend).encode()
    assert read_lines("a.txt", text) == backend
    again = read_lines("a.docx", build_docx(parse(backend)))
    assert [item["text"].lstrip("•  ") for item in parse(again)] == [item["text"] for item in parse(backend)]


def test_contact_suggestions(backend):
    assert contact(backend) == {
        "name": "Jordan Lee", "phone": "(555) 010-0142", "location": "Los Angeles, CA",
        "school": "Example State University", "graduation": "June 2028",
    }


@pytest.mark.parametrize("name,content", [
    ("a.pdf", b"%PDF-1.7 broken"), ("a.pdf", b"not a pdf"), ("a.docx", b"PK\x03\x04 broken"), ("a.docx", docx("<w:p")),
    ("a.docx", docx('<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>')), ("a.txt", b"\xff\xfe\x00bad"), ("a.txt", b"too short"),
    ("a.exe", b"x" * 100), ("a.pdf", b""), ("a.docx", docx("<x>" + " " * (MAX_XML_BYTES + 1) + "</x>")),
])
def test_unreadable_files_explain_themselves(name, content):
    with pytest.raises(ResumeError) as error:
        read_lines(name, content)
    assert str(error.value).endswith((".", "!"))


def test_names_in_any_script_survive_the_tailored_file():
    lines = ["李明 Nguyễn Đức", "Skills", "Python, SQL, Git", "Projects", "Map", "• Built a <map> & legend for 3 cities"]
    assert read_lines("a.docx", build_docx(parse(lines)))[0] == "李明 Nguyễn Đức"
    assert "Built a <map> & legend for 3 cities" in read_lines("a.docx", build_docx(parse(lines)))[-1]


@pytest.mark.parametrize("text,value", [
    ("June 2028", (2028, 6)), ("Sept. 2027", (2027, 9)), ("05/2027", (2027, 5)), ("2027-12", (2027, 12)), ("soon", None), ("", None),
])
def test_graduation_dates(text, value):
    assert parse_month(text) == value


@pytest.mark.parametrize("text,skills", [
    ("Java", {"Java"}), ("JavaScript", {"JavaScript"}), ("Node.js", {"Node.js"}), ("MySQL", {"MySQL"}),
    ("I went to react quickly in Spring 2026 and go home", set()), ("Built a CI/CD pipeline", {"CI/CD"}), ("C++", {"C++"}),
])
def test_skills_are_not_confused(text, skills):
    assert set(matching.find_skills(text)) == skills


def test_single_letter_skills_count_only_in_a_skills_section():
    assert "C" not in matching.find_skills("Vitamin C and R squared")
    assert {"C", "R"} <= set(matching.find_skills("C, R, Python", True))


def test_scores_stay_in_range_and_explain_themselves(backend, jobs):
    for lines in (backend, ["Nobody", "Skills", "none"], []):
        facts = matching.resume_facts(lines)
        for job in jobs.values():
            result = matching.score_resume(facts, "June 2028", job)
            assert 0 <= result["score"] <= 100 and matching.reason(result, job, "June 2028")


def test_graduation_outside_the_window_lowers_the_score_and_says_why(backend, jobs):
    job, facts = jobs["quillfield-backend"], matching.resume_facts(backend)
    late, right = (matching.score_resume(facts, text, job) for text in ("June 2028", "May 2027"))
    assert right["score"] - late["score"] == 15 and "between December 2026 and August 2027" in matching.reason(late, job, "June 2028")


def feed(catalog, backend, **extra):
    profile = {"fields": {"graduation": "June 2028"}, "answers": [], "resumes": [{"lines": backend}], **extra}
    return matching.rank_feed(catalog, profile, date(2026, 11, 30))


def test_feed_is_best_first_with_no_sponsorship_last(catalog, backend):
    roles = feed(catalog, backend)
    excluded = [bool(role["job"]["sponsorship"].get("excludes")) for role in roles]
    assert excluded == sorted(excluded) and any(excluded)
    scores = [role["result"]["score"] for role in roles if not role["job"]["sponsorship"].get("excludes")]
    assert scores == sorted(scores, reverse=True)
    assert max(role["result"]["score"] for role in roles if role["job"]["sponsorship"].get("excludes")) > min(scores)


def test_the_students_own_sponsorship_answer_never_changes_ranking(catalog, backend):
    question = catalog["questions"]["sponsorship"]
    orders = [
        [role["job"]["id"] for role in feed(catalog, backend, answers=[{**question, "value": value}])] for value in ("Yes", "No")
    ]
    assert orders[0] == orders[1]


def test_closed_and_past_deadline_roles_drop_out(catalog, backend):
    assert "quillfield-mobile" not in [role["job"]["id"] for role in feed(catalog, backend)]
    catalog["employers"][0]["jobs"][0]["closes"] = "2026-11-29"
    assert catalog["employers"][0]["jobs"][0]["id"] not in [role["job"]["id"] for role in feed(catalog, backend)]


def test_every_listed_skill_is_one_the_matcher_knows(jobs):
    known = {*matching.SKILLS["aliases"], *matching.SKILLS["exact_case"], *matching.SKILLS["skills_section_only"]}
    for job in jobs.values():
        assert set(job["required"] + job["preferred"]) <= known, job["id"]


def test_skills_are_not_tied_to_work_without_the_students_word(backend, jobs):
    job = jobs["northstar-backend"]
    assert not [edit for edit in tailoring.suggest(backend, job) if edit["kind"] == "confirm"]
    line = tailoring.confirmation_questions(parse(backend), job["required"] + job["preferred"])[0]["choices"][0]["line"]
    edit = next(edit for edit in tailoring.suggest(backend, job, {"Docker": line}) if edit["kind"] == "confirm")
    assert edit["after"].endswith("using Docker") and edit["sources"][0]["text"] == edit["before"]


def test_a_skill_not_on_the_resume_cannot_be_confirmed_in(backend, jobs):
    job = dict(jobs["northstar-backend"], preferred=["Kubernetes"])
    assert not [edit for edit in tailoring.suggest(backend, job, {"Kubernetes": 10}) if edit["kind"] == "confirm"]


def test_tampered_edits_cannot_reach_the_file(backend, jobs):
    edit = next(edit for edit in tailoring.suggest(backend, jobs["northstar-backend"]) if edit["kind"] == "skills")
    with pytest.raises(ValueError):
        tailoring.apply(backend, [{**edit, "after": edit["after"] + ", Kubernetes"}])


def test_two_confirmed_skills_on_one_line_read_naturally(backend):
    job = {"id": "j", "title": "T", "required": ["Docker", "Java"], "preferred": []}
    confirmations = {"Docker": 17, "Java": 17}
    edits = [edit for edit in tailoring.suggest(backend, job, confirmations) if edit["kind"] == "confirm"]
    text = next(item["text"] for item in tailoring.apply(backend, edits, confirmations) if item["id"] == 17)
    assert text.endswith("for 4 departments, using Docker and Java")


def test_tailored_file_is_tied_to_one_role_and_leaves_the_original_alone(backend, jobs):
    original = list(backend)
    resume = {"label": "Backend", "lines": backend}
    edits = tailoring.suggest(backend, jobs["northstar-backend"])
    one = tailoring.tailored_file(resume, edits, {}, "Northstar", jobs["northstar-backend"])
    same = tailoring.tailored_file(resume, edits, {}, "Northstar", jobs["northstar-backend"])
    other = tailoring.tailored_file(resume, edits, {}, "Harborline", jobs["harborline-data"])
    assert one["sha256"] == same["sha256"] and one["name"] != other["name"] and one["job_id"] == "northstar-backend"
    assert backend == original


def test_moving_a_project_keeps_every_line(backend, jobs):
    edits = [edit for edit in tailoring.suggest(backend, jobs["northstar-backend"]) if edit["kind"] == "move"]
    moved = tailoring.apply(backend, edits)
    assert sorted(item["id"] for item in moved) == [item["id"] for item in parse(backend)]
    texts = [item["text"] for item in moved]
    assert texts.index("Campus Inventory API") < texts.index("Course Planner")


def test_a_tailored_docx_keeps_the_students_own_layout():
    import io
    import zipfile

    import tailoring
    from docx_fixture import formatted_resume
    from resume import digest, read_lines

    content = formatted_resume([
        ("Avery Chen", "name"), ("Skills", "section"), ("Languages: Java, Git, Docker, postgres, Python", "text"),
        ("Projects", "section"), ("Course Planner", "heading"), ("Built a schedule builder for |60 classmates", "bullet"),
        ("Inventory API", "heading"), ("Designed postgres tables for lab equipment", "bullet"),
    ])
    lines = read_lines("r.docx", content)
    resume = {"name": "r.docx", "label": "Backend", "content": content, "lines": lines, "sha256": digest(content)}
    job = {"id": "j", "title": "Backend Intern", "required": ["Python", "PostgreSQL"], "preferred": ["Docker"]}
    edits = tailoring.suggest(lines, job)
    assert {edit["kind"] for edit in edits} == {"move", "skills", "term"}
    built = tailoring.tailored_file(resume, edits, {}, "Acme", job)
    assert built["kept_layout"]
    archive = zipfile.ZipFile(io.BytesIO(built["content"]))
    xml = archive.read("word/document.xml").decode()
    assert "Garamond" in xml and 'mc:Ignorable="w14"' in xml and "numId" in xml and "word/styles.xml" in archive.namelist()
    assert [line.lstrip("• ") for line in read_lines("t.docx", built["content"])] == [item["text"].lstrip("• ") for item in built["lines"]]
    assert built["sha256"] == tailoring.tailored_file(resume, edits, {}, "Acme", job)["sha256"]


def test_unsafe_docx_files_fall_back_to_the_plain_version():
    from docx_fixture import formatted_resume
    from resume import edit_docx, parse, read_lines

    content = formatted_resume([
        ("Avery Chen, State University", "name"), ("Projects", "section"), ("Campus Inventory App", "heading"),
        ("Built the inventory app for the campus lab", "bullet"),
    ])
    before = parse(read_lines("r.docx", content))
    changed = [{**item, "text": item["text"].replace("Built", "Rebuilt")} for item in before]
    assert edit_docx(content, before, changed) is not None
    import io
    import zipfile

    def with_document(transform):
        source, output = zipfile.ZipFile(io.BytesIO(content)), io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            for name in source.namelist():
                data = source.read(name)
                archive.writestr(name, transform(data) if name == "word/document.xml" else data)
        return output.getvalue()

    assert edit_docx(with_document(lambda xml: xml.replace(b"<w:body>", b"<w:body><w:txbxContent/>")), before, changed) is None
    assert edit_docx(with_document(lambda xml: xml.replace(b"the campus lab", b"the campus<w:tab/> lab")), before, changed) is None
    assert edit_docx(b"not a zip", before, changed) is None
