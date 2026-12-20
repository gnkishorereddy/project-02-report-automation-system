FROM node:22-slim AS web
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim
COPY --from=ghcr.io/astral-sh/uv:0.8.17 /uv /usr/local/bin/uv
WORKDIR /app
ENV PYTHONUNBUFFERED=1 DATA_DIR=/app/data REPORT_DIR=/app/data/reports
COPY pyproject.toml requirements.txt README.md ./
COPY research_and_analyst/ research_and_analyst/
RUN uv pip install --system --no-cache -r requirements.txt
COPY --from=web /ui/dist frontend/dist
EXPOSE 8000

CMD ["uvicorn", "research_and_analyst.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
