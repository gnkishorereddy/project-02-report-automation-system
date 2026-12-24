"""Validate claim verdicts, calculate citation coverage and render evidence-based reports."""

from urllib.parse import urlsplit

from research_and_analyst.schemas.research import (
    ClaimReview,
    ClaimStatus,
    ReportOutline,
)


def publisher_family(host: str) -> str:
    """Group common publisher subdomains for corroboration checks."""
    parts = host.split(".")
    # Keep a country-specific public suffix together with the publisher name.
    country_suffix = (
        len(parts) >= 3
        and len(parts[-1]) == 2
        and parts[-2] in {"co", "gov", "ac", "org", "com"}
    )
    if country_suffix:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def validate_reviews(
    claims: list[dict],
    reviews: list[ClaimReview],
    passages: list[dict],
    sources: list[dict],
    *,
    cross_verify: bool,
):
    """Check the verifier's cited evidence and enforce independent-source requirements."""
    by_claim = {review.claim_id: review for review in reviews}
    source_hosts = {
        source["id"]: (
            "user-provided"
            if "user_provided_content" in source.get("credibility_indicators", [])
            else source["publisher"]
        )
        for source in sources
    }
    by_passage = {
        passage["id"]: source_hosts[passage["source_id"]] for passage in passages
    }
    output = []
    for claim in claims:
        allowed = set(claim["evidence_ids"]) & by_passage.keys()
        judge = by_claim.get(claim["id"])
        if judge is None:
            output.append(
                ClaimReview(
                    claim_id=claim["id"],
                    status=ClaimStatus.INSUFFICIENT,
                    supporting_ids=[],
                    conflicting_ids=[],
                    explanation="The verifier did not return an assessment.",
                ).model_dump(mode="json")
            )
            continue
        support = sorted(allowed.intersection(judge.supporting_ids))
        conflicts = sorted(allowed.intersection(judge.conflicting_ids))
        status, reason = _review_verdict(
            judge, support, conflicts, by_passage, cross_verify
        )
        output.append(
            ClaimReview(
                claim_id=claim["id"],
                status=status,
                supporting_ids=support,
                conflicting_ids=conflicts,
                explanation=reason,
            ).model_dump(mode="json")
        )
    return output


def _review_verdict(
    judge: ClaimReview,
    support: list[str],
    conflicts: list[str],
    passage_publishers: dict[str, str],
    cross_verify: bool,
) -> tuple[ClaimStatus, str]:
    """Apply citation and publisher requirements to a verifier's verdict."""
    status = judge.status
    if status is ClaimStatus.SUPPORTED:
        if conflicts or not support:
            verdict = ClaimStatus.CONTRADICTED if conflicts else ClaimStatus.INSUFFICIENT
            return verdict, "The cited records do not establish uncontested support."
        if cross_verify:
            publishers = {
                publisher_family(passage_publishers[passage]) for passage in support
            }
            if len(publishers) < 2:
                return (
                    ClaimStatus.PARTIAL,
                    "Support came from one publisher. Independent corroboration was unavailable.",
                )
    elif status is ClaimStatus.CONTRADICTED and not conflicts:
        return ClaimStatus.INSUFFICIENT, "The verifier did not provide a valid conflicting citation."
    elif status is ClaimStatus.PARTIAL and not support:
        return ClaimStatus.INSUFFICIENT, "The verifier did not provide a valid supporting citation."
    return status, judge.explanation


def citation_coverage(reviews: list[dict]) -> float:
    """Calculate the fraction of assessed claims with verified supporting evidence."""
    if not reviews:
        return 0.0
    supported = sum(
        row["status"] == ClaimStatus.SUPPORTED and bool(row["supporting_ids"])
        for row in reviews
    )
    return supported / len(reviews)


def single_line(text: str) -> str:
    """Normalize report text to a single line and escape citation-like characters."""
    return " ".join(text.split()).translate(
        str.maketrans({"[": "［", "]": "］", "<": "‹", ">": "›"})
    )


def _report_sections(
    outline: ReportOutline | None, supported: list[str]
) -> list[tuple[str, list[str]]]:
    """Keep the outline's order and collect verified claims omitted from it."""
    sections = []
    if outline:
        supported_ids = set(supported)
        sections = [
            (section.title, [key for key in section.claim_ids if key in supported_ids])
            for section in outline.sections
        ]
    assigned_claims = {key for _, keys in sections for key in keys}
    remaining = [key for key in supported if key not in assigned_claims]
    if remaining:
        sections.append(("Additional verified findings", remaining))
    return [(title, keys) for title, keys in sections if keys]


def render_report(state, outline: ReportOutline | None) -> str:
    """Assemble the Markdown report from verified claims, limitations and source citations."""
    claims = {row["id"]: row for row in state["claims"]}
    reviews = {row["claim_id"]: row for row in state["reviews"]}
    sources = {row["id"]: row for row in state["sources"]}
    passages = {row["id"]: row for row in state["passages"]}
    references: dict[str, int] = {}

    def citations(ids: list[str]) -> str:
        source_ids = list(
            dict.fromkeys(passages[p]["source_id"] for p in ids if p in passages)
        )
        return " ".join(
            f"[{references.setdefault(sid, len(references) + 1)}]" for sid in source_ids
        )

    def verified_claim_line(claim_id: str) -> str:
        """Format a verified statement and its evidence citations."""
        statement = single_line(claims[claim_id]["statement"])
        references = citations(reviews[claim_id]["supporting_ids"])
        return f"- {statement} {references}"

    title = outline.title if outline else state["topic"]
    supported = [
        key
        for key, review in reviews.items()
        if review["status"] == ClaimStatus.SUPPORTED
    ]
    sections = _report_sections(outline, supported)
    summary = [verified_claim_line(key) for key in supported[:3]]
    if not summary:
        summary = ["Available evidence did not establish verified findings."]
    lines = [
        f"# {single_line(title)}",
        "",
        "## Executive summary",
        *summary,
        "",
        "## Table of contents",
        "- Research objective and introduction",
        "- Methodology",
        "- Findings",
        "- Unresolved contradictions and limitations",
        "- Conclusion",
        "- References",
        "",
        "## Research objective and introduction",
        single_line(state["plan"]["objective"]),
        "",
        single_line(state["plan"]["scope"]),
        "",
        "## Methodology",
        (
            f"{len(state['analysts'])} analysts gathered and assessed {len(sources)} distinct sources "
            f"over {state['iteration']} research round(s). Findings were checked at claim level."
        ),
        "",
        "## Findings",
    ]
    if not sections:
        lines.append("No verified claims met the evidence standard for this report.")
    emitted = set()
    for title, keys in sections:
        fresh = [key for key in keys if key not in emitted]
        if fresh:
            lines += ["", f"### {single_line(title)}"]
        for key in fresh:
            emitted.add(key)
            lines.append(verified_claim_line(key))
    lines += ["", "## Unresolved contradictions and limitations"]
    for key, review in reviews.items():
        if review["status"] != ClaimStatus.SUPPORTED:
            citation = citations(review["supporting_ids"] + review["conflicting_ids"])
            lines.append(
                f"- **{review['status'].replace('_', ' ')}** — {single_line(claims[key]['statement'])} "
                f"{citation} ({single_line(review['explanation'])})"
            )
    for question in state.get("critique", {}).get("missing_questions", []):
        lines.append(f"- Open question — {single_line(question)}")
    for contradiction in state.get("critique", {}).get("possible_contradictions", []):
        lines.append(f"- Possible contradiction — {single_line(contradiction)}")
    lines += [
        "",
        "## Conclusion",
        f"{len(supported)} of {len(claims)} assessed claims satisfied the configured evidence standard.",
        "",
        "## References",
    ]
    for sid, index in references.items():
        source = sources[sid]
        url = source["url"]
        if urlsplit(url).scheme in {"http", "https"}:
            provenance = (
                " (user-provided content)"
                if "user_provided_content" in source.get("credibility_indicators", [])
                else ""
            )
            lines.append(
                f"[{index}] {single_line(source['title'])}{provenance} — {url}"
            )
    if not references:
        lines.append("No sources met the requirements for citation.")
    return "\n".join(lines) + "\n"
