"""Convert generated Markdown reports into Word documents and PDF files."""

from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer


def write_docx(markdown: str, destination: Path) -> None:
    """Write report headings, paragraphs and bullets to a DOCX document."""
    document = Document()
    for line in markdown.splitlines():
        heading, space, text = line.partition(" ")
        if space and heading in {"#", "##", "###"}:
            document.add_heading(text, level=len(heading))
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
        heading, space, text = line.partition(" ")
        if space and heading in {"#", "##", "###"}:
            story.append(Paragraph(escape(text), styles[f"Heading{len(heading)}"]))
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
