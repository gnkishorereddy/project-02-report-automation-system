"""Run the background research queue and apply report retention."""

from datetime import UTC, datetime, timedelta
from threading import Event, Thread

from sqlalchemy import select

from research_and_analyst.database.db_config import sqlite_checkpointer
from research_and_analyst.database.models import ReportVersion, ResearchJob, ResearchRun
from research_and_analyst.logger import GLOBAL_LOGGER
from research_and_analyst.reporting.storage import ReportStorage
from research_and_analyst.workers.execution import execute_locked


class BackgroundResearch:
    """Run one research job at a time inside the API process."""

    def __init__(self, sessions, settings):
        self.sessions = sessions
        self.settings = settings
        self.wake = Event()
        self.stop = Event()
        self.thread = Thread(target=self.run, name="research-worker", daemon=True)

    def start(self):
        """Recover interrupted pending jobs and start the worker thread."""
        with self.sessions.begin() as db:
            for job in db.scalars(
                select(ResearchJob).where(ResearchJob.status.in_(["running", "queued"]))
            ):
                run = db.get(ResearchRun, job.run_id)
                job.status = "cancelled" if run.status == "cancelled" else "pending"
                if job.status == "pending":
                    run.status = "pending"
        self.thread.start()

    def dispatch(self, job_id: str):
        # Jobs are already committed by the API; the database is the queue.
        """Wake the worker after a new job has been committed."""
        self.wake.set()

    def close(self):
        """Signal shutdown and wait for the worker thread to finish."""
        self.stop.set()
        self.wake.set()
        self.thread.join()

    def next_job(self):
        """Find the oldest pending job whose research session is active."""
        with self.sessions() as db:
            return db.scalar(
                select(ResearchJob.id)
                .join(ResearchRun)
                .where(
                    ResearchJob.status == "pending", ResearchRun.status != "cancelled"
                )
                .order_by(ResearchJob.updated_at, ResearchJob.id)
                .limit(1)
            )

    def run(self):
        """Poll the database queue and execute jobs with SQLite checkpoints."""
        while not self.stop.is_set():
            self.wake.clear()
            try:
                job_id = self.next_job()
                if job_id:
                    with sqlite_checkpointer(self.settings) as saver:
                        execute_locked(self.sessions, saver, self.settings, job_id)
                    continue
            except Exception as exc:  # noqa: BLE001 - recover on the next poll
                GLOBAL_LOGGER.error(
                    "Background research failed", error_type=type(exc).__name__
                )
            self.wake.wait(timeout=1)


def apply_retention(sessions, settings):
    """Remove report versions older than the configured retention period."""
    oldest = datetime.now(UTC) - timedelta(days=settings.report_retention_days)
    store = ReportStorage(settings.report_dir)
    with sessions.begin() as db:
        versions = db.scalars(
            select(ReportVersion).where(ReportVersion.created_at < oldest)
        ).all()
        for version in versions:
            store.delete(version.id)
            db.delete(version)
