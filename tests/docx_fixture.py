"""A formatted DOCX résumé built by hand, with the parts Word adds that a plain writer drops."""

import io
import zipfile

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _p(text, *, bullet=False, bold=False, style=None):
    props = ""
    if style:
        props += f'<w:pStyle w:val="{style}"/>'
    if bullet:
        props += '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
    run = '<w:rPr><w:rFonts w:ascii="Garamond" w:hAnsi="Garamond"/>' + ("<w:b/>" if bold else "") + '<w:sz w:val="22"/></w:rPr>'
    if "|" in text:  # Two runs, so the edit has to collapse them.
        first, second = text.split("|")
        runs = f'<w:r>{run}<w:t xml:space="preserve">{first}</w:t></w:r><w:r>{run}<w:t>{second}</w:t></w:r>'
    else:
        runs = f'<w:r>{run}<w:t>{text}</w:t></w:r>'
    return f'<w:p w14:paraId="1A2B3C4D"><w:pPr>{props}</w:pPr>{runs}</w:p>'


def formatted_resume(lines):
    """Each line is (text, kind) with kind one of name, section, heading, bullet, text."""
    body = "".join(
        _p(text, bullet=kind == "bullet", bold=kind in {"name", "section", "heading"},
           style="Heading1" if kind == "section" else None)
        for text, kind in lines
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_W}" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" mc:Ignorable="w14">'
        f'<w:body>{body}<w:sectPr><w:pgSz w:w="12240" w:h="15840"/></w:sectPr></w:body></w:document>'
    )
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "word/styles.xml": f'<w:styles xmlns:w="{_W}"><w:style w:styleId="Heading1"/></w:styles>',
        "word/document.xml": document,
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()
