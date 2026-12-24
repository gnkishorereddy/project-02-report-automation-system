import json
from io import BytesIO
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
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
from research_and_analyst.database.models import (
    Base,
    EvidenceRecord,
    ResearchJob,
    ResearchRun,
    User,
)
from research_and_analyst.utils.model_loader import ResearchLimitError
from research_and_analyst.workers.execution import (
    execute_locked,
    save_research_failure,
    snapshot_evidence,
)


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


def test_cost_budget_requires_pricing_but_research_can_start_without_it(tmp_path):
    config_path = tmp_path / "models.yaml"
    config_path.write_text(
        "llm:\n  unpriced:\n    provider: groq\n    model_name: example-unpriced\n"
        "  priced:\n    provider: openai\n    model_name: example-priced\n"
        "    input_usd_per_million: 1\n    output_usd_per_million: 2\n",
        encoding="utf-8",
    )
    settings = Settings(
        config_path=config_path,
        data_dir=tmp_path,
        llm_provider="unpriced",
        jwt_secret="a-local-test-key-with-more-than-32-characters",
    )
    sessions = initialize_database(settings)
    app = create_app(settings, sessions=sessions, publisher=lambda _: None)
    with TestClient(app) as client:
        register(client, "budget-owner")
        profiles = {
            item["id"]: item for item in client.get("/api/v1/config").json()["profiles"]
        }
        assert not profiles["unpriced"]["cost_budget_supported"]
        assert profiles["priced"]["cost_budget_supported"]
        data = {"topic": "Transit", "mode": "quick"}
        response = client.post("/api/v1/research", json=data | {"max_cost_usd": 1})
        assert response.status_code == 422
        assert "Clear the optional USD cost budget" in response.json()["detail"]
        assert client.post("/api/v1/research", json=data).status_code == 202
        assert (
            client.post(
                "/api/v1/research",
                json=data | {"model_profile": "priced", "max_cost_usd": 1},
            ).status_code
            == 202
        )
    sessions.kw["bind"].dispose()


def test_config_refreshes_model_metadata_and_mode_limits_together(tmp_path):
    config_path = tmp_path / "models.yaml"
    settings = Settings(
        config_path=config_path,
        data_dir=tmp_path,
        llm_provider="primary",
        jwt_secret="a-local-test-key-with-more-than-32-characters",
    )
    base_config = (
        "llm:\n  primary:\n    provider: openai\n    model_name: example\n"
        "    input_usd_per_million: 0\n    output_usd_per_million: 0\n"
    )
    config_path.write_text(base_config, encoding="utf-8")
    app = create_app(settings, publisher=lambda _: None)
    with TestClient(app) as client:
        register(client, "config-owner")
        original = client.get("/api/v1/config").json()
        assert original["profiles"][0]["cost_budget_supported"]
        assert original["modes"]["quick"]["iterations"] == 1

        config_path.write_text(
            base_config.replace("model_name: example", "model_name: updated")
            + "    fallback: alternate\n"
            + "  alternate:\n    provider: groq\n    model_name: unpriced\n"
            + "research_modes:\n  quick:\n    iterations: 2\n",
            encoding="utf-8",
        )
        updated = client.get("/api/v1/config").json()
        assert updated["default_profile"] == "primary"
        assert updated["profiles"][0]["model"] == "updated"
        assert not updated["profiles"][0]["cost_budget_supported"]
        assert updated["modes"]["quick"]["iterations"] == 2


def test_existing_sqlite_database_can_add_research_titles_and_profile(tmp_path):
    settings = Settings(data_dir=tmp_path)
    sessions = initialize_database(settings)
    with sessions.kw["bind"].begin() as connection:
        connection.exec_driver_sql("ALTER TABLE research_runs DROP COLUMN title")
        connection.exec_driver_sql("ALTER TABLE users DROP COLUMN email")
        connection.exec_driver_sql("ALTER TABLE users DROP COLUMN photo")
        connection.exec_driver_sql(
            "ALTER TABLE report_versions DROP COLUMN approved_at"
        )
        connection.exec_driver_sql(
            "ALTER TABLE report_versions DROP COLUMN evaluation_approved_at"
        )
        connection.exec_driver_sql(
            "INSERT INTO users (id, username, password) VALUES (1, 'legacy', 'unused')"
        )
        connection.exec_driver_sql(
            "INSERT INTO research_runs (id, user_id, topic, status) VALUES ('legacy-run', 1, 'Original question', 'completed')"
        )
    reopened = initialize_database(settings)
    initialize_database(settings)
    with reopened() as db:
        run = db.get(ResearchRun, "legacy-run")
        assert run.topic == "Original question"
        assert run.title is None
        assert run.approved_report_count == 0 and run.latest_report_approved_at is None
        assert run.latest_evaluation_approved_at is None
        user = db.get(User, 1)
        assert user.username == "legacy"
        assert user.email is None and user.photo is None
    reopened.kw["bind"].dispose()


def test_optional_profile_email_and_photo(tmp_path):
    settings = Settings(
        data_dir=tmp_path, jwt_secret="a-local-test-key-with-more-than-32-characters"
    )
    sessions = initialize_database(settings)
    app = create_app(settings, sessions=sessions, publisher=lambda _: None)
    with TestClient(app) as owner, TestClient(app) as other:
        assert (
            other.patch("/api/v1/auth/me", json={"email": "a@example.com"}).status_code
            == 401
        )
        response = owner.post(
            "/api/v1/auth/register",
            json={
                "username": "profile-owner",
                "password": "testing-password",
                "email": "owner@example.com",
            },
        )
        assert response.status_code == 201
        assert response.json()["email"] == "owner@example.com"
        register(other, "profile-other")
        assert other.get("/api/v1/auth/me").json()["email"] is None
        assert (
            owner.patch("/api/v1/auth/me", json={"email": "invalid"}).status_code == 422
        )
        assert (
            owner.patch(
                "/api/v1/auth/me", json={"email": "updated@example.com"}
            ).json()["email"]
            == "updated@example.com"
        )
        image = BytesIO()
        Image.new("RGB", (400, 300), "blue").save(image, format="PNG")
        response = owner.put(
            "/api/v1/auth/me/photo",
            files={"photo": ("avatar.png", image.getvalue(), "image/png")},
        )
        assert response.status_code == 200, response.text
        photo = response.json()["photo"]
        assert photo.startswith("data:image/jpeg;base64,")
        assert (
            owner.put(
                "/api/v1/auth/me/photo",
                files={"photo": ("fake.png", b"not an image", "image/png")},
            ).status_code
            == 422
        )
        assert owner.get("/api/v1/auth/me").json()["photo"] == photo
        assert other.get("/api/v1/auth/me").json()["photo"] is None
        owner.post("/api/v1/auth/logout")
        assert (
            owner.post(
                "/api/v1/auth/login",
                json={"username": "profile-owner", "password": "testing-password"},
            ).json()["photo"]
            == photo
        )
        assert owner.delete("/api/v1/auth/me/photo").json()["photo"] is None
        assert (
            owner.patch("/api/v1/auth/me", json={"email": ""}).json()["email"] is None
        )
    sessions.kw["bind"].dispose()


class ProviderPermissionError(Exception):
    status_code = 403


@pytest.mark.parametrize(
    ("error", "attempts", "original_status", "status", "message"),
    [
        (ConnectionError("private"), 1, "running", "pending", "A retry is scheduled."),
        (ConnectionError("private"), 2, "running", "failed", "Research could not finish."),
        (ProviderPermissionError("private"), 1, "running", "failed", "LLM provider rejected"),
        (ResearchLimitError("Search budget exhausted"), 1, "running", "failed", "Search budget exhausted"),
        (ValueError("private"), 1, "running", "failed", "Research could not finish."),
        (ConnectionError("private"), 1, "cancelled", "cancelled", "Existing error"),
    ],
)
def test_worker_failure_preserves_retry_rules_and_safe_messages(
    tmp_path, error, attempts, original_status, status, message
):
    settings = Settings(data_dir=tmp_path, job_retries=1)
    sessions = initialize_database(settings)
    run_id, job_id = str(uuid4()), str(uuid4())
    with sessions.begin() as db:
        user = User(username="failure-owner", password="unused")
        db.add(user)
        db.flush()
        db.add(
            ResearchRun(
                id=run_id, user_id=user.id, topic="Transit",
                status=original_status, error="Existing error",
            )
        )
        db.flush()
        db.add(ResearchJob(
            id=job_id, run_id=run_id, action="start", status="running", attempts=attempts
        ))

    assert save_research_failure(sessions, settings, run_id, job_id, error, None) == status
    with sessions() as db:
        run = db.get(ResearchRun, run_id)
        assert run.status == db.get(ResearchJob, job_id).status == status
        assert message in run.error
        assert "private" not in run.error
    sessions.kw["bind"].dispose()


def test_evidence_snapshot_merges_metadata_and_replaces_only_supplied_passages(tmp_path):
    sessions = initialize_database(Settings(data_dir=tmp_path))
    with sessions.begin() as db:
        user = User(username="evidence-owner", password="unused")
        db.add(user)
        db.flush()
        run = ResearchRun(id=str(uuid4()), user_id=user.id, topic="Transit", status="running")
        db.add(run)
        db.flush()
        run_id = run.id
        old_passage = {"id": "E1", "source_id": "S1", "text": "Original"}
        snapshot_evidence(
            db, run_id, {
                "sources": [{"id": "S1", "title": "First", "author": "Researcher"}],
                "passages": [old_passage],
            },
        )

    with sessions.begin() as db:
        snapshot_evidence(
            db, run_id, {
                "sources": [
                    {"id": "S1", "title": "Updated"},
                    {"id": "S2", "title": "New"},
                    {"id": "S2", "publisher": "Second publisher"},
                ],
                "passages": [{"id": "E2", "source_id": "S2", "text": "New"}],
            },
        )
        first = db.get(EvidenceRecord, (run_id, "S1"))
        second = db.get(EvidenceRecord, (run_id, "S2"))
        assert first.source == {"id": "S1", "title": "Updated", "author": "Researcher"}
        assert first.passages == [old_passage]
        assert second.source == {
            "id": "S2", "title": "New", "publisher": "Second publisher"
        }
        assert [passage["id"] for passage in second.passages] == ["E2"]

        replacement = {"id": "E3", "source_id": "S1", "text": "Replacement"}
        snapshot_evidence(
            db, run_id, {"sources": [{"id": "S1"}], "passages": [replacement]}
        )
        assert first.passages == [replacement]
        assert [passage["id"] for passage in second.passages] == ["E2"]
    sessions.kw["bind"].dispose()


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
            assert events.headers["cache-control"] == "no-store"
            assert events.headers["x-accel-buffering"] == "no"
            event_id, data, separator = list(events.iter_lines())
            run_state = json.loads(data.removeprefix("data: "))
            assert event_id == f"id: {run_state['updated_at']}"
            assert separator == ""
            assert run_state["id"] == run_id
            assert run_state["status"] == "awaiting_feedback"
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
        history = "/api/v1/research"
        assert [run["id"] for run in client.get(
            history, params={"collection": "reports", "report_approval": "pending"}
        ).json()] == [run_id]
        assert client.get(
            history, params={"collection": "reports", "report_approval": "approved"}
        ).json() == []
        assert [run["id"] for run in client.get(
            history, params={"collection": "sources"}
        ).json()] == [run_id]
        assert client.get(history, params={"search": "%"}).json() == []
        assert client.get(history, params={"search": " TRANSIT "}).json()[0]["id"] == run_id
        assert client.get(path + "/sources").json()
        versions = client.get(path + "/reports").json()
        assert len(versions) == 1
        first_approval = path + "/reports/" + versions[0]["id"] + "/approval"
        evaluation_approval = (
            path + "/reports/" + versions[0]["id"] + "/evaluation-approval"
        )
        assert versions[0]["approved_at"] is None
        markdown = client.get(path + "/reports/" + versions[0]["id"] + "/md")
        assert "Only municipal bus service" in markdown.text
        with TestClient(app) as other:
            register(other, "approval-other")
            assert other.put(first_approval).status_code == 404
            assert other.put(evaluation_approval).status_code == 404
        evaluated = client.put(evaluation_approval).json()
        assert evaluated["latest_evaluation_approved_at"]
        assert evaluated["latest_report_approved_at"] is None
        assert evaluated["evaluation"] == status["evaluation"]
        assert (
            client.delete(evaluation_approval).json()["latest_evaluation_approved_at"]
            is None
        )
        assert client.put(evaluation_approval).json()["latest_evaluation_approved_at"]
        approved = client.put(first_approval).json()
        assert approved["latest_report_approved_at"]
        assert approved["approved_report_count"] == 1
        assert approved["evaluation"] == status["evaluation"]
        assert (
            client.put(first_approval).json()["latest_report_approved_at"]
            == approved["latest_report_approved_at"]
        )
        assert (
            len(
                client.get(
                    "/api/v1/research?collection=reports&report_approval=approved"
                ).json()
            )
            == 1
        )
        assert (
            client.get(
                "/api/v1/research?collection=reports&report_approval=pending"
            ).json()
            == []
        )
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
        assert versions[0]["approved_at"] is None
        assert versions[1]["approved_at"]
        assert versions[0]["evaluation_approved_at"] is None
        assert versions[1]["evaluation_approved_at"]
        assert client.get(path).json()["latest_report_approved_at"] is None
        assert client.get(path).json()["latest_approved_report_id"] == versions[1]["id"]
        assert (
            len(
                client.get(
                    "/api/v1/research?collection=reports&report_approval=pending"
                ).json()
            )
            == 1
        )
        assert client.delete(first_approval).json()["approved_report_count"] == 0
        assert (
            client.get(
                "/api/v1/research?collection=reports&report_approval=approved"
            ).json()
            == []
        )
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
