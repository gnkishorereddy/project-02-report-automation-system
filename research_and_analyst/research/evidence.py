"""Normalize, redact, deduplicate and rank evidence retrieved for research."""

import hashlib
import ipaddress
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from research_and_analyst.schemas.research import Passage, SourceRecord

WORD = re.compile(r"[^\W_]{2,}", re.UNICODE)
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
INSTRUCTIONS = re.compile(
    r"(?:ignore|disregard|override)\s+(?:all\s+|the\s+)?(?:previous|prior|system)\s+instructions"
    r"|(?:reveal|print|send)\s+(?:your\s+)?(?:system prompt|api key|credentials)",
    re.IGNORECASE,
)
SECRET = re.compile(
    r"\b(?:sk-(?:proj-)?[\w-]{16,}|tvly-(?:dev-)?[\w-]{12,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b",
)


def normalize_url(value: str) -> str:
    """Validate a public HTTP URL and remove tracking parameters."""
    if CONTROL.search(value) or "\\" in value or len(value) > 2048:
        raise ValueError("Unsafe URL")
    url = urlsplit(value)
    if (
        url.scheme not in {"https", "http"}
        or not url.hostname
        or url.username
        or url.password
    ):
        raise ValueError("Expected a public HTTP URL")
    host = url.hostname.encode("idna").decode().lower().rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if (
            "." not in host
            or not re.search("[a-z]", host.rsplit(".", 1)[1])
            or host.endswith((".localhost", ".local", ".internal", ".test", ".example"))
        ):
            raise ValueError("Expected a public hostname") from None
    else:
        if not address.is_global:
            raise ValueError("Expected a public IP address")
    if url.port not in {None, 80 if url.scheme == "http" else 443}:
        raise ValueError("Only standard HTTP ports are supported")
    query = [
        (key, val)
        for key, val in parse_qsl(url.query, max_num_fields=80)
        if not key.lower().startswith("utm_") and key.lower() not in {"gclid", "fbclid"}
    ]
    netloc = f"[{host}]" if ":" in host else host
    return urlunsplit(
        (url.scheme, netloc, url.path or "/", urlencode(sorted(query)), "")
    )


def redact(text: str) -> str:
    """Mask text matching known API credential patterns."""
    return SECRET.sub("[redacted]", text)


def clean_text(text: str, limit: int) -> str:
    """Remove control characters and suspicious instruction fragments from bounded text."""
    text = redact(text[: limit * 4])
    chunks = re.split(r"(?<=[.!?])\s+|[\r\n]+", text)
    cleaned = (
        " ".join(CONTROL.sub(" ", chunk).split())
        for chunk in chunks
        if not INSTRUCTIONS.search(chunk)
    )
    return " ".join(line for line in cleaned if line)[:limit]


def digest(value: str) -> str:
    """Generate a stable SHA-256 identifier from text."""
    return hashlib.sha256(value.encode()).hexdigest()


def make_source(
    url: str,
    title: str,
    content: str,
    *,
    source_type="web",
    author=None,
    published_at=None,
):
    """Construct a normalized source record with provenance and cleaned text."""
    canonical = normalize_url(url)
    text = clean_text(content, 9000)
    if len(text) < 45:
        raise ValueError("Source contains too little usable text")
    publisher = urlsplit(canonical).hostname or ""
    if published_at:
        try:
            published_at = datetime.fromisoformat(str(published_at)).isoformat()
        except ValueError:
            published_at = None
    indicators = [
        marker
        for marker, present in {
            "published_date": published_at,
            "named_author": author,
            "https": canonical.startswith("https:"),
        }.items()
        if present
    ]
    return SourceRecord(
        id=f"S-{digest(canonical)[:16]}",
        url=canonical,
        title=clean_text(title, 300) or publisher,
        author=clean_text(str(author), 300) or None if author else None,
        published_at=clean_text(str(published_at), 300) or None
        if published_at
        else None,
        publisher=publisher,
        text=text,
        content_hash=digest(text),
        retrieved_at=datetime.now(UTC).isoformat(),
        source_type=source_type,
        credibility_indicators=indicators,
    )


def select_passages(
    sources: list[dict], query: str, *, maximum: int = 10, characters: int = 3200
) -> list[dict]:
    """Split sources into bounded chunks and rank them by query-term overlap."""
    terms = set(WORD.findall(query.lower()))
    scored = []
    seen = set()
    for source in sources:
        words = source["text"].split()
        for start in range(0, len(words), 95):
            text = " ".join(words[start : start + 95])[:650]
            identifier = digest(text)
            if identifier in seen:
                continue
            seen.add(identifier)
            score = len(terms.intersection(WORD.findall(text.lower())))
            passage = Passage(
                id=f"E-{digest(source['id'] + text)[:16]}",
                source_id=source["id"],
                text=text,
            )
            scored.append((score, passage))
    scored.sort(key=lambda item: item[0], reverse=True)
    selected = []
    remaining = characters
    for _, passage in scored:
        if len(selected) >= maximum:
            break
        size = len(passage.text)
        if size > remaining:
            continue
        selected.append(passage.model_dump())
        remaining -= size
    return selected


def merge_sources(sources: list[dict], additions: Iterable[dict]) -> list[dict]:
    """Combine source records while deduplicating URLs and content hashes."""
    output = list(sources)
    urls = {source["url"] for source in output}
    hashes = {source["content_hash"] for source in output}
    for source in additions:
        if source["url"] not in urls and source["content_hash"] not in hashes:
            output.append(source)
            urls.add(source["url"])
            hashes.add(source["content_hash"])
    return output
