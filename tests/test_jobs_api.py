from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from test_research_graph import OfflineSearch, ResearchModel

from research_and_analyst.api.main import create_app
from research_and_analyst.config.settings import Settings
from research_and_analyst.database.db_config import (
    initialize_database,
    sqlite_checkpointer,
)
from research_and_analyst.database.models import Base, ResearchJob, ResearchRun
from research_and_analyst.workers.execution import execute_locked


def register(client, username):
    response = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "testing-password"},
    )
    assert response.status_code == 201, response.text


def test_api_jwt_refresh_and_research_ownership():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    published = []
    app = create_app(
        Settings(jwt_secret="a-local-test-key-with-more-than-32-characters"),
        sessions=sessions,
        publisher=published.append,
    )
    with TestClient(app) as owner, TestClient(app) as other:
        assert owner.get("/api/v1/research").status_code == 401
        register(owner, "owner")
        register(other, "other")
        initial_refresh = owner.cookies.get("research_refresh")
        assert owner.post("/api/v1/auth/refresh").status_code == 200
        assert owner.cookies.get("research_refresh") != initial_refresh
        project = owner.post("/api/v1/projects", json={"name": "Transit study"}).json()
        response = owner.post(
            "/api/v1/research",
            headers={"origin": "http://testserver"},
            json={"topic": "Transit", "project_id": project["id"], "mode": "quick"},
        )
        assert response.status_code == 202, response.text
        run = response.json()
        assert run["status"] == "pending" and published
        assert not run["report_available"]
        assert other.get(f"/api/v1/research/{run['id']}").status_code == 404
        assert other.get(f"/api/v1/research/{run['id']}/sources").status_code == 404
        assert (
            other.patch(
                f"/api/v1/research/{run['id']}", json={"title": "Denied"}
            ).status_code
            == 404
        )
        renamed_run = owner.patch(
            f"/api/v1/research/{run['id']}", json={"title": "City transport review"}
        ).json()
        assert renamed_run["title"] == "City transport review"
        assert renamed_run["topic"] == "Transit"
        assert (
            owner.get("/api/v1/research?search=city%20transport").json()[0]["id"]
            == run["id"]
        )
        assert (
            owner.patch(
                f"/api/v1/research/{run['id']}", json={"title": "  "}
            ).status_code
            == 422
        )
        renamed = owner.patch(
            f"/api/v1/projects/{project['id']}", json={"name": "Renamed study"}
        )
        assert renamed.json()["name"] == "Renamed study"
        assert (
            other.patch(
                f"/api/v1/projects/{project['id']}", json={"name": "Denied"}
            ).status_code
            == 404
        )
        assert (
            owner.get("/api/v1/research?search=transit&mode=quick&sort=updated").json()[
                0
            ]["id"]
            == run["id"]
        )
        assert owner.get("/api/v1/research?collection=reports").json() == []
        assert owner.delete(f"/api/v1/research/{run['id']}").status_code == 409
        assert (
            other.post(
                "/api/v1/research",
                json={"topic": "Transit", "project_id": project["id"]},
            ).status_code
            == 404
        )
        assert (
            owner.post(
                f"/api/v1/research/{run['id']}/cancel",
                headers={"origin": "https://other.example"},
            ).status_code
            == 403
        )
        assert (
            owner.post(f"/api/v1/research/{run['id']}/cancel").json()["status"]
            == "cancelled"
        )
        assert owner.delete(f"/api/v1/research/{run['id']}").status_code == 204
        assert owner.get(f"/api/v1/research/{run['id']}").status_code == 404
        assert owner.get("/api/v1/research").json() == []
        assert owner.post("/api/v1/auth/logout").status_code == 204
        assert owner.get("/api/v1/research").status_code == 401
    engine.dispose()


def test_existing_sqlite_database_can_add_research_titles(tmp_path):
    settings = Settings(data_dir=tmp_path)
    sessions = initialize_database(settings)
    with sessions.kw["bind"].begin() as connection:
        connection.exec_driver_sql("ALTER TABLE research_runs DROP COLUMN title")
        connection.exec_driver_sql(
            "INSERT INTO users (id, username, password) VALUES (1, 'legacy', 'unused')"
        )
        connection.exec_driver_sql(
            "INSERT INTO research_runs (id, user_id, topic, status) VALUES ('legacy-run', 1, 'Original question', 'completed')"
        )
    reopened = initialize_database(settings)
    with reopened() as db:
        run = db.get(ResearchRun, "legacy-run")
        assert run.topic == "Original question"
        assert run.title is None
    reopened.kw["bind"].dispose()


def test_job_interrupt_resume_duplicate_delivery_and_versions_on_sqlite(tmp_path):
    from research_and_analyst.database.models import User

    settings = Settings(
        data_dir=tmp_path / "data",
        report_dir=tmp_path,
        jwt_secret="a-local-test-key-with-more-than-32-characters",
    )
    sessions = initialize_database(settings)
    engine = sessions.kw["bind"]
    published = []
    app = create_app(settings, sessions=sessions, publisher=published.append)
    with TestClient(app) as client:
        name = "research-" + str(uuid4())[:8]
        register(client, name)
        result = client.post(
            "/api/v1/research",
            json={"topic": "Compare transit systems", "mode": "standard"},
        )
        assert result.status_code == 202, result.text
        run_id = result.json()["id"]
        path = f"/api/v1/research/{run_id}"
        with sqlite_checkpointer(settings) as saver:
            saver.setup()
            execute_locked(
                sessions,
                saver,
                settings,
                published[0],
                model=ResearchModel(),
                search=OfflineSearch(),
            )
        status = client.get(path).json()
        assert status["approval"]["stage"] == "plan", status
        added = client.post(
            path + "/sources/upload",
            data={
                "file_type": "text",
                "source_url": "https://municipal.example.com/transit",
            },
            files={
                "document": (
                    "transit.txt",
                    b"The municipality offers local buses, and several bus routes serve its transit center.",
                    "text/plain",
                )
            },
        )
        assert added.status_code == 201, added.text
        assert (
            added.json()["source"]["credibility_indicators"][-1]
            == "user_provided_content"
        )
        with client.stream("GET", path + "/events") as events:
            assert events.status_code == 200
            assert "awaiting_feedback" in next(
                line for line in events.iter_lines() if line.startswith("data: ")
            )
        response = client.post(
            path + "/feedback", json={"feedback": "Only municipal bus service"}
        )
        assert response.status_code == 202, response.text
        with sqlite_checkpointer(settings) as saver:
            execute_locked(
                sessions,
                saver,
                settings,
                published[1],
                model=ResearchModel(),
                search=OfflineSearch(),
            )
            execute_locked(
                sessions,
                saver,
                settings,
                published[1],
                model=ResearchModel(),
                search=OfflineSearch(),
            )
        status = client.get(path).json()
        assert status["status"] == "completed", status
        assert status["report_available"] is True
        assert client.get(path + "/sources").json()
        versions = client.get(path + "/reports").json()
        assert len(versions) == 1
        markdown = client.get(path + "/reports/" + versions[0]["id"] + "/md")
        assert "Only municipal bus service" in markdown.text
        revision = client.post(
            path + "/revisions", json={"feedback": "Clarify transit comparisons"}
        )
        assert revision.status_code == 202
        assert revision.json()["status"] == "pending"
        assert revision.json()["stage"] == "revise_report"
        with sqlite_checkpointer(settings) as saver:
            execute_locked(
                sessions,
                saver,
                settings,
                published[2],
                model=ResearchModel(),
                search=OfflineSearch(),
            )
            saver.delete_thread(run_id)
        versions = client.get(path + "/reports").json()
        assert len(versions) == 2
        assert versions[0]["revision_instructions"] == "Clarify transit comparisons"
        assert versions[1]["revision_instructions"] is None
        with sessions() as db:
            assert db.get(ResearchRun, run_id).status == "completed"
            assert all(
                entry.status == "done"
                for entry in db.scalars(
                    select(ResearchJob).where(ResearchJob.run_id == run_id)
                )
            )
        with sessions.begin() as db:
            db.delete(db.scalar(select(User).where(User.username == name)))
    engine.dispose()


def test_default_background_worker_resumes_after_app_restart(tmp_path, monkeypatch):
    from functools import partial
    from time import monotonic, sleep

    from research_and_analyst.workers import tasks

    settings = Settings(
        data_dir=tmp_path / "data",
        report_dir=tmp_path / "reports",
        jwt_secret="a-local-test-key-with-more-than-32-characters",
    )
    monkeypatch.setattr(
        tasks,
        "execute_locked",
        partial(execute_locked, model=ResearchModel(), search=OfflineSearch()),
    )

    def wait_for(client, path, expected):
        deadline = monotonic() + 10
        while monotonic() < deadline:
            result = client.get(path).json()
            if result["status"] == expected:
                return result
            assert result["status"] != "failed", result
            sleep(0.05)
        pytest.fail(f"Research did not reach {expected}: {result}")

    with TestClient(create_app(settings)) as client:
        register(client, "restart-owner")
        result = client.post(
            "/api/v1/research", json={"topic": "Transit", "mode": "standard"}
        )
        assert result.status_code == 202, result.text
        path = f"/api/v1/research/{result.json()['id']}"
        assert (
            wait_for(client, path, "awaiting_feedback")["approval"]["stage"] == "plan"
        )

    with TestClient(create_app(settings)) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={
                    "username": "restart-owner",
                    "password": "testing-password",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                path + "/feedback", json={"feedback": "Approve transit scope"}
            ).status_code
            == 202
        )
        assert wait_for(client, path, "completed")["report_available"]
        versions = client.get(path + "/reports").json()
        assert len(versions) == 1
        assert client.get(
            path + f"/reports/{versions[0]['id']}/pdf"
        ).content.startswith(b"%PDF")

    initialize_database(settings).kw["bind"].dispose()
