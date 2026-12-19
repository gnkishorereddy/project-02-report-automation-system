import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from research_and_analyst.reporting.exporters import write_docx, write_pdf


class ReportStorage:
    def __init__(self, directory: Path):
        self.directory = directory.resolve()

    def path(self, run_id: str, extension: str) -> Path:
        if extension not in {"md", "docx", "pdf"}:
            raise ValueError("Unsupported report format")
        return self.directory / str(UUID(run_id)) / f"report.{extension}"

    def save(self, run_id: str, markdown: str) -> None:
        for extension, writer in (
            ("md", None),
            ("docx", write_docx),
            ("pdf", write_pdf),
        ):
            destination = self.path(run_id, extension)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
                path = Path(temporary.name)
            try:
                if writer is None:
                    path.write_text(markdown, encoding="utf-8")
                else:
                    writer(markdown, path)
                os.replace(path, destination)
            finally:
                path.unlink(missing_ok=True)

    def delete(self, run_id: str) -> None:
        for extension in ("md", "docx", "pdf"):
            self.path(run_id, extension).unlink(missing_ok=True)
        folder = self.path(run_id, "md").parent
        if folder.is_dir():
            folder.rmdir()
