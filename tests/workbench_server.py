"""Run the default SQLite Workbench with offline research fixtures for Playwright."""

from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import uvicorn
from test_research_graph import OfflineSearch, ResearchModel

from research_and_analyst.api.main import create_app
from research_and_analyst.config.settings import Settings
from research_and_analyst.workers.execution import execute_locked


def main():
    with TemporaryDirectory(prefix="workbench-e2e-") as temporary:
        root = Path(temporary)
        settings = Settings(
            data_dir=root / "data",
            report_dir=root / "reports",
            jwt_secret="workbench-e2e-session-cookie-key-only",
        )
        runner = partial(execute_locked, model=ResearchModel(), search=OfflineSearch())
        with patch("research_and_analyst.workers.tasks.execute_locked", runner):
            uvicorn.run(
                create_app(settings), host="127.0.0.1", port=58112, log_level="warning"
            )


if __name__ == "__main__":
    main()
