import operator
from typing import Annotated, TypedDict

import pytest
from fastapi.testclient import TestClient
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from research_and_analyst.api.main import create_app
from research_and_analyst.config.settings import ModelCatalog, Settings
from research_and_analyst.database.db_config import sqlite_checkpointer
from research_and_analyst.database.models import (
    Base,
    ReportVersion,
    ResearchJob,
    ResearchRun,
    User,
)
from research_and_analyst.reporting.storage import ReportStorage
from research_and_analyst.utils.model_loader import ModelLoader


def test_model_profile_validation():
    with pytest.raises(ValidationError, match="Unknown model profiles"):
        ModelCatalog.model_validate({"llm": {}, "agent_models": {"planner": "unknown"}})
    loader = ModelLoader(Settings(llm_provider="openai", openai_api_key="test"))
    model = loader.load_llm(structured=True)
    assert model is loader.load_llm()
    assert model.model_name == loader.catalog.llm["openai"].model_name


def test_configuration_uses_sqlite(tmp_path):
    settings = Settings(data_dir=tmp_path)
    assert settings.sqlite_url().database == str(tmp_path / "research.db")
    assert settings.checkpoint_path == tmp_path / "checkpoints.db"


def test_generated_signing_key_keeps_login_across_restart(tmp_path):
    settings = Settings(data_dir=tmp_path, report_dir=tmp_path, jwt_secret=None)
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/v1/auth/register",
            json={"username": "researcher", "password": "testing"},
        )
        assert response.status_code == 201
        cookies = dict(client.cookies)

    with TestClient(create_app(settings)) as client:
        client.cookies.update(cookies)
        assert client.get("/api/v1/auth/me").json()["username"] == "researcher"
        assert client.post("/api/v1/auth/refresh").status_code == 200


def test_browser_auth_and_report_isolation(tmp_path):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    settings = Settings(
        report_dir=tmp_path, jwt_secret="a-local-test-key-with-more-than-32-characters"
    )
    run_id = "240be28e-2eec-42db-90cd-fb9bce19fd91"
    with TestClient(
        create_app(settings, sessions=sessions, publisher=lambda job_id: None)
    ) as client:
        assert client.get("/health").status_code == 200
        root = client.get("/", follow_redirects=False)
        assert root.status_code == 303 and root.headers["location"] == "/app/"
        assert client.get("/app/").status_code == 200
        assert client.get("/static/css/styles.css").status_code == 404
        assert client.get("/dashboard").status_code == 404
        assert (
            client.post("/api/v1/research", json={"topic": "scope"}).status_code == 401
        )
        for user in ("owner", "reader"):
            assert (
                client.post(
                    "/api/v1/auth/register",
                    json={"username": user, "password": "testing"},
                ).status_code
                == 201
            )
        with sessions.begin() as db:
            owner = db.query(User).filter_by(username="owner").one()
            db.add(
                ResearchRun(
                    id=run_id, user_id=owner.id, topic="Evidence", status="completed"
                )
            )
            db.flush()
            db.add(ResearchJob(id=run_id, run_id=run_id, action="start", status="done"))
            db.flush()
            db.add(ReportVersion(id=run_id, run_id=run_id, version=1, evaluation={}))
        ReportStorage(tmp_path).save(run_id, "# Evidence\n\n- A source")
        assert (
            client.post(
                "/api/v1/auth/login", json={"username": "reader", "password": "testing"}
            ).status_code
            == 200
        )
        report_path = f"/api/v1/research/{run_id}/reports/{run_id}"
        assert client.get(report_path + "/pdf").status_code == 404
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "owner", "password": "testing"},
            follow_redirects=False,
        )
        assert "HttpOnly" in login.headers["set-cookie"]
        assert client.get(report_path + "/md").text.startswith("# Evidence")
        assert client.get(report_path + "/pdf").content.startswith(b"%PDF")
        assert client.get(report_path + "/docx").content.startswith(b"PK")
    engine.dispose()


class PauseState(TypedDict):
    answers: Annotated[list[str], operator.add]


def pause_graph(checkpointer):
    workflow = StateGraph(PauseState)
    workflow.add_node("approval", lambda state: {"answers": [interrupt("approve")]})
    workflow.add_edge(START, "approval")
    workflow.add_edge("approval", END)
    return workflow.compile(checkpointer=checkpointer)


def test_sqlite_checkpoint_resumes_after_reopening(tmp_path):
    from uuid import uuid4

    settings = Settings(data_dir=tmp_path)
    thread_id = str(uuid4())
    config = {"configurable": {"thread_id": thread_id}}
    with sqlite_checkpointer(settings) as saver:
        saver.setup()
        paused = pause_graph(saver).invoke({"answers": []}, config)
        assert paused["__interrupt__"][0].value == "approve"
    with sqlite_checkpointer(settings) as saver:
        graph = pause_graph(saver)
        try:
            assert graph.invoke(Command(resume="yes"), config)["answers"] == ["yes"]
        finally:
            saver.delete_thread(thread_id)
