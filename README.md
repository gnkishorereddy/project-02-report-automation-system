# Research Workbench

An agentic AI research and report generation system built with FastAPI, React, LangGraph and SQLite. It generates research plans, runs specialized analysts in parallel, collects and verifies evidence, and exports cited reports in Markdown, PDF and DOCX.

## Architecture

```mermaid
flowchart LR
    UI[React UI] --> API[FastAPI]
    API --> DB[(SQLite)]
    API --> Worker[Background research thread]
    Worker --> Graph[LangGraph]
    Graph --> LLM[Model providers]
    Graph --> Search[Tavily / Wikipedia]
    Graph --> Checkpoints[(SQLite checkpoints)]
    Graph --> Reports[Report exports]
```

The LangGraph workflow plans research, creates analysts, pauses for user approval, searches and aggregates evidence, checks claims, writes the report and evaluates its quality. Bounded research and revision loops control time, tokens and search calls. Quick, Standard and Deep research modes are available. Deep mode also pauses for findings approval.

## Local setup

Install Python 3.11, UV and Node 22. Copy `.env.example` to `.env`. Set a random `JWT_SECRET` of at least 32 characters, the selected model's credentials and an optional Tavily API key. Wikipedia is the search fallback.

```sh
uv venv --python 3.11
uv pip install -e .
npm --prefix frontend ci
npm --prefix frontend run build
uv run --no-project python main.py
```

On Windows PowerShell, use `npm.cmd` if PowerShell blocks the npm script.

If the pre-built `frontend/dist/` directory is included in the checkout, you can skip both npm commands and run the Python application directly. Rebuild the frontend when its source changes.

### Editable package installation

`pyproject.toml` defines the Python distribution and uses setuptools to discover the `research_and_analyst` package, including its subpackages and configuration files. Its runtime dependencies come directly from `requirements.txt`.

`uv pip install -e .` installs those dependencies and registers the project in `.venv` as an editable package. Python imports resolve to the source checkout, so code changes take effect without reinstalling the project. To install only dependencies, use `uv pip install -r requirements.txt`. Neither command creates a UV lock file.

The generated `*.egg-info/` package metadata is ignored by Git.

Open http://127.0.0.1:8000/ or http://127.0.0.1:8000/app/ for the React Workbench, or http://127.0.0.1:8000/docs for the API. The original forms are available as a fallback when the frontend has not been built. For development with automatic reload:

```sh
uv run --no-project uvicorn research_and_analyst.api.main:app --reload
```

SQLAlchemy creates missing tables in `data/research.db`. LangGraph stores checkpoints in `data/checkpoints.db`; reports use `generated_report/` by default. Change `DATA_DIR` and `REPORT_DIR` to configure storage. Future schema changes require explicit updates.

Use the **Manage research** menu on a session or the three-dot menu beside a research title to rename it or remove a finished session from the workspace. Renaming preserves its original question; removal hides its reports and evidence from the workspace. Drag the right edge of the left sidebar to adjust its width. The width is saved in the browser; double-click the divider to reset it.

## Model providers

Set `LLM_PROVIDER` to a profile in [configuration.yaml](research_and_analyst/config/configuration.yaml). OpenAI, Gemini and Groq have default profiles. Azure OpenAI, Anthropic and Bedrock can be configured as additional profiles. Per-agent overrides, research limits, optional fallbacks and model pricing are configured in the same file.

Each model profile declares a context window and maximum output tokens. The gateway estimates the complete request size, reserves output capacity, and batches evidence, claim verification and report outlines to fit the selected profile. Verified claim IDs and citations are merged into one report. Optional `tokens_per_minute` and `requests_per_minute` settings pace calls within a rolling minute; Groq ships with conservative example free-tier caps of 8,000 tokens and 10 requests per minute. Adjust them to match the account's actual quota. Estimates are conservative UTF-8 counts, reconciled with provider-reported usage after each call. A provider rate-limit response can still occur and is handled with its retry delay within the research time budget.

## Docker

The Dockerfile builds React and packages it with the API into one image.

```sh
docker build -t research-workbench .
docker run --rm --name research-workbench --env-file .env --mount source=research_data,target=/app/data -p 127.0.0.1:8000:8000 research-workbench
```

The volume persists the SQLite databases, checkpoints and reports across container restarts.

## Azure deployment

Push the Docker image to Azure Container Registry and deploy it to Azure Container Apps on port 8000. Use one replica, one Uvicorn process and a persistent volume mounted at `/app/data`. Validate SQLite locking and persistence on the selected volume and prevent overlapping application revisions. Use Azure app secrets for provider credentials and `JWT_SECRET`, and enable `COOKIE_SECURE=true` over HTTPS. GitHub Actions can build, push and update the container after resource provisioning. The GitHub Actions workflow and live deployment are pending.

## Tests and evaluation

```sh
uv pip install --group dev
uv run --no-project python -m pytest
uv run --no-project python -m research_and_analyst.evaluation benchmarks/research_cases.json
npm --prefix frontend run test
```

For optional DeepEval, run `uv pip install --group evaluation` and append `--deepeval` to the evaluation command. For browser tests, install Chromium with Playwright and run `npm run test:e2e` from `frontend/`. The suite uses offline model and search fixtures; opt into the live-provider test through `RUN_LIVE_RESEARCH_TEST=1` with configured credentials, pricing and budget.

The runtime measures citation coverage, supported claims, report quality, tokens, latency and estimated cost. Retrieval benchmarks measure Precision@K, Recall@K and MRR. Optional LangSmith traces contain workflow metadata.

## Security and limitations

- Passwords use bcrypt; access and refresh JWTs use HttpOnly cookies. Owned resources are checked on every API request. Rate limits are process-local.
- Keep .env and API credentials private. Rotate any Tavily key previously exposed in a prototype.
- Source passages are treated as untrusted data. Upload limits, structured outputs, citation validation and human approval help control research quality; fact-checking remains subject to model accuracy.
- Jobs and checkpoints persist on disk. A crash between a provider call and its checkpoint can repeat the call. Run one application process.
- Earlier account data in `users.db` can be copied into the current database using `uv run --no-project python -m research_and_analyst.database.import_legacy_users users.db`. Historical exports remain on disk.

## Verification status

31 backend tests passed, one opt-in live-provider test skipped. The React production build and Ruff checks passed. A fresh Docker image build and Azure deployment still require verification.
