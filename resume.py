"""Read a résumé file into lines, and write a tailored copy back out."""

import io
import re
import unicodedata
import zipfile
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

MAX_PAGES = 10
MAX_XML_BYTES = 5_000_000
MAX_LINES = 400
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

SECTIONS = {
    "education": "education", "coursework": "education", "relevant coursework": "education",
    "skills": "skills", "technical skills": "skills", "skills and tools": "skills",
    "languages and tools": "skills", "technologies": "skills",
    "experience": "experience", "work experience": "experience", "professional experience": "experience",
    "relevant experience": "experience", "research experience": "experience", "employment": "experience",
    "internships": "experience", "leadership": "experience", "leadership and activities": "experience",
    "projects": "projects", "project": "projects", "selected project": "projects", "selected projects": "projects",
    "academic projects": "projects", "personal projects": "projects", "technical projects": "projects",
    "summary": "other", "objective": "other", "awards": "other", "honors": "other", "honors and awards": "other",
    "certifications": "other", "publications": "other", "activities": "other", "interests": "other",
    "volunteering": "other",
}
BULLET = re.compile(r"^\s*(?:[•▪◦●‣·*]|[-–]\s|o\s)\s*")
MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)


class ResumeError(ValueError):
    """The file could not be read. The message is safe to show to the student."""


def digest(content):
    return sha256(content).hexdigest()


def _clean(text):
    text = unicodedata.normalize("NFKC", text).replace("­", "").replace("\t", "  ")
    return re.sub(r"[  ]{2,}", "  ", text).strip()


def _pdf_lines(content):
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ResumeError("This PDF is password protected. Upload a copy without a password.")
        if len(reader.pages) > MAX_PAGES:
            raise ResumeError(f"This file has more than {MAX_PAGES} pages. Upload a shorter résumé.")
        return [line for page in reader.pages for line in (page.extract_text() or "").splitlines()]
    except ResumeError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, RecursionError, OSError, ImportError):
        raise ResumeError("BrightSwipe couldn’t read this PDF. Try exporting it again, or upload a DOCX.") from None


def _docx_lines(content):
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if archive.getinfo("word/document.xml").file_size > MAX_XML_BYTES:
                raise ResumeError("This document is too large to read. Upload a shorter résumé.")
            xml = archive.read("word/document.xml")
        if b"<!DOCTYPE" in xml:
            raise ResumeError("BrightSwipe couldn’t read this document. Upload a PDF instead.")
        root = ElementTree.fromstring(xml)
    except ResumeError:
        raise
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, RuntimeError, OSError):
        raise ResumeError("BrightSwipe couldn’t read this document. Upload a PDF instead.") from None
    lines = []
    for paragraph in root.iter(f"{WORD}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{WORD}t":
                parts.append(node.text or "")
            elif node.tag == f"{WORD}tab":
                parts.append("\t")
            elif node.tag == f"{WORD}br":
                parts.append("\n")
        text = "".join(parts)
        if paragraph.find(f"{WORD}pPr/{WORD}numPr") is not None and text.strip():
            text = f"• {text}"
        lines.extend(text.split("\n"))
    return lines


def read_lines(name, content):
    """Return the visible text lines of a résumé, or raise ResumeError."""
    if not content:
        raise ResumeError("This file is empty.")
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        raw = _pdf_lines(content)
    elif suffix == ".docx":
        raw = _docx_lines(content)
    elif suffix == ".txt":
        try:
            raw = content.decode("utf-8-sig").splitlines()
        except UnicodeDecodeError:
            raise ResumeError("Save this text file as UTF-8 and upload it again.") from None
    else:
        raise ResumeError("Upload a PDF, DOCX, or TXT file.")
    lines = [line for line in (_clean(item) for item in raw) if line]
    if sum(len(line) for line in lines) < 40:
        raise ResumeError("BrightSwipe found no readable text. Scanned résumés don’t work yet; upload a text-based file.")
    if len(lines) > MAX_LINES:
        raise ResumeError("This résumé is too long to read. Upload a shorter version.")
    return _join_wrapped(lines)


def section_kind(text):
    key = re.sub(r"[^a-z ]", "", text.casefold().replace("&", "and")).strip()
    return SECTIONS.get(key) if len(text) <= 40 else None


def _join_wrapped(lines):
    joined = []
    for line in lines:
        previous = joined[-1] if joined else ""
        wraps = (
            BULLET.match(previous)
            and not BULLET.match(line)
            and not section_kind(line)
            and not re.search(r"[.!?;:]$", previous)
            and (line[0].islower() or previous.endswith((",", "-")))
        )
        if wraps:
            joined[-1] = f"{previous} {line}"
        else:
            joined.append(line)
    return joined


def parse(lines):
    """Give every line an id and a role. Entries group a heading with its bullets."""
    items, section, entry, kind = [], None, None, "header"
    has_bullets = {}
    current = None
    for text in lines:
        found = section_kind(text)
        if found:
            current = len(has_bullets)
            has_bullets[current] = False
        elif current is not None and BULLET.match(text):
            has_bullets[current] = True

    section_index, next_entry = -1, 0
    for index, text in enumerate(lines):
        found = section_kind(text)
        if found:
            section_index += 1
            section, kind, entry = section_index, found, None
            items.append({"id": index, "text": text, "role": "section", "section": section, "kind": kind, "entry": None})
            continue
        role = "text"
        if kind in {"experience", "projects"}:
            if BULLET.match(text):
                role = "bullet"
                if entry is None:
                    entry, next_entry = next_entry, next_entry + 1
            elif has_bullets.get(section):
                after_bullet = items and items[-1]["role"] == "bullet"
                if entry is None or after_bullet:
                    entry, next_entry = next_entry, next_entry + 1
                role = "heading"
            else:
                entry, next_entry = next_entry, next_entry + 1
                role = "bullet"
        items.append({
            "id": index, "text": BULLET.sub("", text) if role == "bullet" else text,
            "role": role, "section": section, "kind": kind, "entry": entry,
        })
    return items


def entries(items):
    """Return experience and project entries in résumé order."""
    grouped = {}
    for item in items:
        if item["entry"] is not None:
            grouped.setdefault(item["entry"], []).append(item)
    result = []
    for key, group in grouped.items():
        heading = next((item["text"] for item in group if item["role"] == "heading"), None)
        result.append({
            "entry": key, "section": group[0]["section"], "kind": group[0]["kind"],
            "title": heading or group[0]["text"], "items": group,
            "bullets": [item for item in group if item["role"] == "bullet"],
        })
    return result


def contact(lines):
    """Suggest profile details found in the résumé. The student confirms every one."""
    found = {}
    top = "\n".join(lines[:8])
    first = lines[0] if lines else ""
    if re.fullmatch(r"[^\W\d_][^\d@|/:]{1,58}", first) and 2 <= len(first.split()) <= 5:
        found["name"] = first
    phone = re.search(r"(?<!\d)(?:\+?\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)", top)
    if phone:
        found["phone"] = phone.group().strip()
    place = re.search(r"(?:^|[|•·,;]\s*|\s{2})([A-Z][A-Za-z.'’ -]{2,30},\s[A-Z]{2})(?=\s*(?:$|[|•·;]|\s{2}))", top, re.M)
    if place:
        found["location"] = place.group(1).strip()
    for line in lines:
        school = re.search(r"([A-Z][\w.&'’ -]*(?:University|College|Institute)(?: of [A-Z][\w&'’ -]*)?|University of [A-Z][\w&'’, -]*?)(?=\s*(?:$|[|,;•·]|\s{2}|\())", line)
        if school:
            found["school"] = school.group(1).strip()
            break
    for line in lines:
        grad = re.search(rf"(?:expected|graduat\w*|anticipated)[^|]*?({MONTH}\.?\s+20\d\d)", line, re.I)
        if grad:
            found["graduation"] = grad.group(1)
            break
    return found


def parse_month(text):
    """Return (year, month) from text such as 'June 2028' or '06/2028'."""
    match = re.search(rf"({MONTH})\.?,?\s+(20\d\d)", text or "", re.I)
    if match:
        names = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
        return int(match.group(2)), names.index(match.group(1)[:3].lower()) + 1
    match = re.search(r"\b(0?[1-9]|1[0-2])\s*/\s*(20\d\d)\b", text or "")
    if match:
        return int(match.group(2)), int(match.group(1))
    match = re.search(r"\b(20\d\d)-(0[1-9]|1[0-2])\b", text or "")
    return (int(match.group(1)), int(match.group(2))) if match else None


_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
)
_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>'
)


def _paragraph(item, first):
    size, bold, before, indent, border = 21, False, 0, "", ""
    text = item["text"]
    if first:
        size, bold = 34, True
    elif item["role"] == "section":
        size, bold, before = 23, True, 180
        border = '<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="808080"/></w:pBdr>'
    elif item["role"] == "heading":
        bold, before = True, 80
    elif item["role"] == "bullet":
        text = f"•  {text}"
        indent = '<w:ind w:left="284" w:hanging="200"/>'
    run = '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>' + ("<w:b/>" if bold else "")
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]", "", text)
    return (
        f'<w:p><w:pPr>{border}<w:spacing w:before="{before}" w:after="30"/>{indent}</w:pPr>'
        f'<w:r><w:rPr>{run}<w:sz w:val="{size}"/></w:rPr>'
        f'<w:t xml:space="preserve">{escape(clean)}</w:t></w:r></w:p>'
    )


def build_docx(items):
    """Write a plain single-column DOCX. The same items always give the same bytes."""
    body = "".join(_paragraph(item, index == 0) for index, item in enumerate(items))
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        f'{body}<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
        '<w:pgMar w:top="900" w:right="1000" w:bottom="900" w:left="1000" w:header="500" w:footer="500" w:gutter="0"/>'
        '</w:sectPr></w:body></w:document>'
    )
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in (
            ("[Content_Types].xml", _CONTENT_TYPES), ("_rels/.rels", _RELS), ("word/document.xml", document),
        ):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            archive.writestr(info, data.encode("utf-8"))
    return output.getvalue()


_PARAGRAPH = re.compile(rb"<w:p[ >].*?</w:p>|<w:p/>", re.S)
_TEXT_NODE = re.compile(rb"<w:t(?: [^>]*)?>.*?</w:t>|<w:t/>", re.S)


def _paragraph_text(xml):
    """The same text _docx_lines reads from one paragraph, without its bullet."""
    root = ElementTree.fromstring(
        b'<w:root xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">' + xml + b"</w:root>"
    )
    parts = [node.text or "" for node in root.iter(f"{WORD}t")]
    return BULLET.sub("", _clean("".join(parts)))


def edit_docx(content, before, after):
    """Apply edited lines and a new order to the student's own DOCX, keeping its layout.

    `before` and `after` are parsed items with the same ids. Returns None when the file can't be
    edited safely in place (text boxes, tabs or line breaks in an edited line, or a line that
    doesn't map to exactly one paragraph), so the caller writes the plain version instead.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = [(info, archive.read(info.filename)) for info in archive.infolist()]
    except (zipfile.BadZipFile, OSError, RuntimeError):
        return None
    xml = dict((info.filename, data) for info, data in entries).get("word/document.xml")
    if xml is None or b"txbxContent" in xml or b"<!DOCTYPE" in xml:
        return None
    namespaces = b" ".join(re.findall(rb'xmlns:\w+="[^"]*"', xml.split(b">", 2)[1] + b">"))
    spans = list(_PARAGRAPH.finditer(xml))
    try:
        texts = [_paragraph_text(match.group().replace(b"<w:p", b"<w:p " + namespaces, 1)) for match in spans]
    except ElementTree.ParseError:
        return None

    def paragraph_of(text):
        found = [index for index, value in enumerate(texts) if value and value == BULLET.sub("", text)]
        return found[0] if len(found) == 1 else None

    original = {item["id"]: item["text"] for item in before}
    where = {}
    for item in after:
        index = paragraph_of(original[item["id"]])
        changed = item["text"] != original[item["id"]]
        if index is None:
            if changed or [entry["id"] for entry in before] != [entry["id"] for entry in after]:
                return None
            continue
        where[item["id"]] = index

    pieces = [match.group() for match in spans]
    for item in after:
        if item["text"] == original[item["id"]]:
            continue
        piece = pieces[where[item["id"]]]
        if b"<w:tab/>" in piece or b"<w:br/>" in piece or b"<w:br " in piece:
            return None
        nodes = list(_TEXT_NODE.finditer(piece))
        if not nodes:
            return None
        new = BULLET.sub("", item["text"]).encode("utf-8")
        new = escape(new.decode("utf-8")).encode("utf-8")
        rebuilt, last = [], 0
        for position, node in enumerate(nodes):
            rebuilt.append(piece[last:node.start()])
            rebuilt.append(b'<w:t xml:space="preserve">' + new + b"</w:t>" if position == 0 else b"<w:t></w:t>")
            last = node.end()
        rebuilt.append(piece[last:])
        pieces[where[item["id"]]] = b"".join(rebuilt)

    # A move only reorders paragraphs that sit next to each other in the file.
    order = [where[item["id"]] for item in after if item["id"] in where]
    slots = sorted(order)
    if order != slots:
        moved = [index for index, slot in zip(order, slots) if index != slot]
        low, high = min(moved), max(moved)
        for left, right in zip(spans[low:high], spans[low + 1:high + 1]):
            if xml[left.end():right.start()].strip():
                return None
    arranged = {slot: pieces[index] for slot, index in zip(slots, order)}
    out, last = [], 0
    for index, match in enumerate(spans):
        out.append(xml[last:match.start()])
        out.append(arranged.get(index, pieces[index]))
        last = match.end()
    out.append(xml[last:])
    document = b"".join(out)

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for info, data in entries:
            copy = zipfile.ZipInfo(info.filename, date_time=(1980, 1, 1, 0, 0, 0))
            copy.compress_type, copy.create_system = zipfile.ZIP_DEFLATED, 3
            archive.writestr(copy, document if info.filename == "word/document.xml" else data)
    return output.getvalue()
