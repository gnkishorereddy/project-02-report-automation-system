"""Convert generated Markdown reports into Word documents and PDF files."""

from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer


def _heading(line: str) -> tuple[int, str] | None:
    """Recognize the three Markdown heading levels supported by both exports."""
    marker, space, text = line.partition(" ")
    if space and marker in {"#", "##", "###"}:
        return len(marker), text
    return None


def write_docx(markdown: str, destination: Path) -> None:
    """Write report headings, paragraphs and bullets to a DOCX document."""
    document = Document()
    for line in markdown.splitlines():
        heading = _heading(line)
        if heading is not None:
            level, text = heading
            document.add_heading(text, level=level)
        elif line.startswith("- "):
            document.add_paragraph(line[2:], style="List Bullet")
        elif line.strip():
            document.add_paragraph(line)
    document.save(destination)


def write_pdf(markdown: str, destination: Path) -> None:
    """Render a readable PDF report with page formatting."""
    styles = getSampleStyleSheet()
    story = []
    for line in markdown.splitlines():
        heading = _heading(line)
        if heading is not None:
            level, text = heading
            story.append(Paragraph(escape(text), styles[f"Heading{level}"]))
        elif line.strip():
            story.append(Paragraph(escape(line), styles["BodyText"]))
        else:
            story.append(Spacer(1, 6))

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont("Helvetica", 9)
        canvas.drawCentredString(document.pagesize[0] / 2, 32, f"Page {document.page}")
        canvas.restoreState()

    SimpleDocTemplate(str(destination)).build(
        story, onFirstPage=footer, onLaterPages=footer
    )
