from typing import Protocol

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from tavily import TavilyClient

from research_and_analyst.config.settings import Settings
from research_and_analyst.research.evidence import make_source
from research_and_analyst.research.parsers import parse_document


class SearchInput(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    max_results: int = Field(default=4, ge=1, le=8)


class SearchBackend(Protocol):
    def search(self, query: str, max_results: int = 4) -> list[dict]: ...


class WebSearch:
    def __init__(self, settings: Settings):
        key = settings.tavily_api_key
        self.tavily = (
            TavilyClient(api_key=key.get_secret_value())
            if key and key.get_secret_value()
            else None
        )
        self.full_text = settings.search_full_text
        self.tool = StructuredTool.from_function(
            self.search,
            name="search_research_sources",
            args_schema=SearchInput,
            description="Search public sources for evidence about a research question.",
        )

    def search(self, query: str, max_results: int = 4) -> list[dict]:
        if self.tavily is None:
            return self.wikipedia(query, max_results)
        response = self.tavily.search(
            query,
            max_results=max_results,
            timeout=15,
            include_raw_content="markdown" if self.full_text else False,
        )
        records = []
        for item in response.get("results", [])[:max_results]:
            try:
                content = item.get("content", "")
                if raw := item.get("raw_content"):
                    extracted, _ = parse_document(raw[:36000].encode(), "markdown")
                    content = extracted or content
                records.append(
                    make_source(
                        item.get("url", ""),
                        item.get("title", ""),
                        content,
                        author=item.get("author"),
                        published_at=item.get("published_date"),
                    ).model_dump()
                )
            except (ValueError, TypeError, AttributeError):
                continue
        return records

    def wikipedia(self, query: str, max_results: int = 4) -> list[dict]:
        response = httpx.get(
            "https://en.wikipedia.org/w/api.php",
            timeout=12,
            params={
                "format": "json",
                "action": "query",
                "generator": "search",
                "gsrsearch": query,
                "gsrlimit": max_results,
                "prop": "extracts|info",
                "inprop": "url",
                "explaintext": 1,
                "exintro": 1,
                "exchars": 1500,
            },
            headers={
                "User-Agent": "LocalResearchReport/1.0 (Wikipedia source retrieval)"
            },
        )
        response.raise_for_status()
        records = []
        for item in response.json().get("query", {}).get("pages", {}).values():
            try:
                records.append(
                    make_source(
                        item["fullurl"],
                        item["title"],
                        item.get("extract", ""),
                        source_type="encyclopedia",
                    ).model_dump()
                )
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
        return records
