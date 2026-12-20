"""Extract bounded text and metadata from supported source-document formats."""

import json
from io import BytesIO

from bs4 import BeautifulSoup
from pypdf import PdfReader

from research_and_analyst.research.evidence import clean_text

MAX_BYTES = 4_000_000
MAX_PAGES = 20


def parse_document(content: bytes, file_type: str) -> tuple[str, dict]:
    """Decode PDF, HTML, JSON, text or Markdown and clean the extracted content."""
    if len(content) > MAX_BYTES:
        raise ValueError("Document exceeds the extraction limit")
    metadata = {}
    if file_type == "pdf":
        pdf = PdfReader(BytesIO(content))
        if pdf.is_encrypted or len(pdf.pages) > MAX_PAGES:
            raise ValueError("Use an unencrypted PDF with at most 20 pages")
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        if pdf.metadata:
            metadata = {"title": pdf.metadata.title, "author": pdf.metadata.author}
    else:
        decoded = content.decode("utf-8-sig")
        if file_type == "html":
            soup = BeautifulSoup(decoded, "html.parser")
            for item in soup(
                [
                    "script",
                    "style",
                    "nav",
                    "footer",
                    "noscript",
                    "header",
                    "aside",
                    "form",
                ]
            ):
                item.decompose()
            selected = soup.find("main") or soup.find("article") or soup
            text = selected.get_text(" ", strip=True)
            metadata["title"] = soup.title.get_text(strip=True) if soup.title else None
        elif file_type == "json":
            value = json.loads(decoded)
            text = json.dumps(value, ensure_ascii=False)
        elif file_type in {"text", "markdown"}:
            text = decoded
        else:
            raise ValueError("Unsupported document type")
    return clean_text(text, 9000), {k: v for k, v in metadata.items() if v}
