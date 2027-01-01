"""Only synthetic, fixed strings enter the renderer."""
import json
import os
import subprocess
import tempfile
from pathlib import Path
from xml.etree import ElementTree
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.oxml.ns import qn
from sources import digest

EVIDENCE = {
    "E01": ("identity", "Alex Example"),
    "E02": ("employment", "Senior Software Engineer, Example Studio, 2022–2026"),
    "E03": ("employment", "Built a React and TypeScript dashboard for support teams to review open requests and assign follow-up work."),
    "E04": ("employment", "Implemented a Node.js service that recorded changes to request ownership in PostgreSQL."),
    "E05": ("personal prototype", "Prototyped a search tool for personal notes using Python and a local language model."),
}
TEMPLATE = [
    ("Title", "E01"), ("Normal", "Synthetic sample for review only"),
    ("Heading 1", "Experience"), ("Normal", "E02"), ("Normal", "E03"),
    ("Normal", "E04"), ("Heading 1", "Personal project"), ("Normal", "E05"),
]


def audit(lines):
    expected = [EVIDENCE[k][1] if k in EVIDENCE else k for _, k in TEMPLATE]
    if lines != expected:
        raise ValueError("Evidence mismatch")


def validate_pdf(path, lines):
    raw = subprocess.check_output(["pdftotext", "-bbox", path, "-"], timeout=15)
    pages = ElementTree.fromstring(raw).findall(".//{*}page")
    if len(pages) != 1:
        raise ValueError("Unexpected page count")
    words = pages[0].findall(".//{*}word")
    if [w.text for w in words] != " ".join(lines).split():
        raise ValueError("PDF text mismatch")
    for w in words:
        for axis, size in [("x", "width"), ("y", "height")]:
            if not 36 <= float(w.get(axis+"Min")) < float(w.get(axis+"Max")) <= float(pages[0].get(size))-36:
                raise ValueError("PDF overflow")


def render(root, job):
    manifest = dict(job=job, evidence=EVIDENCE, template=TEMPLATE, version=1, status="DRAFT")
    content = json.dumps(manifest, sort_keys=True).encode()
    target = root / digest(content)
    if target.exists():
        saved = json.loads((target/"audit.json").read_text())
        checks = saved.pop("checksums")
        if json.dumps(saved, sort_keys=True).encode() != content or any(
            digest((target/name).read_bytes()) != checks[name] for name in ("resume.pdf","resume.docx")
        ):
            raise ValueError("Packet integrity check failed")
        return target

    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        folder = work/"packet"
        folder.mkdir()
        doc = Document()
        section = doc.sections[0]
        section.page_width, section.page_height = Inches(8.5), Inches(11)
        section.left_margin = section.right_margin = Inches(1)
        for name, size in [("Normal",12), ("Heading 1",15), ("Title",19)]:
            style = doc.styles[name]
            style.font.name = "Times New Roman"
            style.font.size = Pt(size)
            style.font.color.rgb = RGBColor(0,0,0)
            for attr in list(style.element.rPr.rFonts.attrib):
                if attr.lower().endswith("theme"):
                    del style.element.rPr.rFonts.attrib[attr]
            for border in style.element.xpath("./w:pPr/w:pBdr/w:bottom"):
                border.set(qn("w:val"), "nil")
            style.paragraph_format.space_before = Pt(12 if name=="Heading 1" else 0)
            style.paragraph_format.space_after = Pt(6)
            style.paragraph_format.line_spacing = 1.1
        for style, key in TEMPLATE:
            doc.add_paragraph(EVIDENCE[key][1] if key in EVIDENCE else key, style)
        path = folder/"resume.docx"
        doc.save(path)
        lines = [p.text for p in Document(path).paragraphs]
        audit(lines)
        subprocess.run(["soffice", "-env:UserInstallation="+(work/"profile").as_uri(),
                        "--headless","--convert-to","pdf","--outdir",folder,path],
                       env={"HOME":tmp,"PATH":os.environ["PATH"],"LANG":"C.UTF-8"},
                       check=True, timeout=45)
        validate_pdf(folder/"resume.pdf", lines)
        manifest["checksums"] = {p.name:digest(p.read_bytes()) for p in folder.iterdir()}
        (folder/"audit.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
        folder.rename(target)
    return target
