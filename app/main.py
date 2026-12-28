from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import Settings, get_settings
from app.db import get_usage, init_db, log_call
from app.llm import LLMError, complete
from app.pr_review import review_pr
from app.rag import query_diff, query_rag
from app.schemas import (
    AskRequest,
    AskResponse,
    DiffChunk,
    DiffRequest,
    DiffResponse,
    ModelUsage,
    PRReviewComment,
    ReviewPRRequest,
    ReviewPRResponse,
    UsageResponse,
    VersionsResponse,
    VersionStats,
)
from app.vector_db import get_version_stats


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db(get_settings().usage_db_path)
    yield


app = FastAPI(title="ShiftWise — Spring Boot Migration Assistant", version="0.2.0", lifespan=lifespan)

STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

SettingsDep = Annotated[Settings, Depends(get_settings)]


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    """Serve the ShiftWise Web UI."""
    return FileResponse(STATIC_DIR / "index.html")


def _log_error_and_raise(db: str, exc: LLMError) -> None:
    log_call(
        db,
        model="unknown",
        input_tokens=0,
        output_tokens=0,
        cost_usd=0.0,
        fallback_used=False,
        latency_ms=0.0,
        status="error",
    )
    raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/health")
def health(settings: SettingsDep) -> dict:
    """Liveness: the process is up. Must be fast and must not call the LLM or the DB."""
    return {"status": "ok", "app": settings.app_name, "environment": settings.environment}


@app.post("/ask")
def ask(body: AskRequest, settings: SettingsDep) -> AskResponse:
    db = settings.usage_db_path
    try:
        result, citations = query_rag(
            question=body.question,
            version=body.version,
            top_k=body.top_k,
            settings=settings,
            completer=complete,
        )
    except LLMError as exc:
        _log_error_and_raise(db, exc)
    log_call(
        db,
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cost_usd=result.cost_usd,
        fallback_used=result.fallback_used,
        latency_ms=result.latency_ms,
    )
    return AskResponse(
        answer=result.text,
        model=result.model,
        fallback_used=result.fallback_used,
        version=body.version,
        citations=citations,
    )


@app.post("/diff")
def diff(body: DiffRequest, settings: SettingsDep) -> DiffResponse:
    """Compare two Spring Boot versions side-by-side with verified citations and unified diff."""
    db = settings.usage_db_path
    try:
        res = query_diff(
            query=body.query,
            from_version=body.from_version,
            to_version=body.to_version,
            top_k=body.top_k,
            settings=settings,
            completer=complete,
        )
    except LLMError as exc:
        _log_error_and_raise(db, exc)
    log_call(
        db,
        model=res.model,
        input_tokens=res.input_tokens,
        output_tokens=res.output_tokens,
        cost_usd=res.cost_usd,
        fallback_used=res.fallback_used,
        latency_ms=res.latency_ms,
    )
    return DiffResponse(
        query=body.query,
        from_version=res.from_version,
        to_version=res.to_version,
        summary=res.summary,
        model=res.model,
        fallback_used=res.fallback_used,
        from_chunks=[DiffChunk(**c) for c in res.from_chunks],
        to_chunks=[DiffChunk(**c) for c in res.to_chunks],
        from_citations=res.from_citations,
        to_citations=res.to_citations,
        unified_diff=res.unified_diff,
    )


@app.post("/review-pr")
def review_pull_request(body: ReviewPRRequest, settings: SettingsDep) -> ReviewPRResponse:
    """Review an upgrade PR diff against version-locked Spring Boot source chunks."""
    db = settings.usage_db_path
    try:
        res = review_pr(
            diff=body.diff,
            from_version=body.from_version,
            to_version=body.to_version,
            top_k=body.top_k,
            settings=settings,
            completer=complete,
        )
    except LLMError as exc:
        _log_error_and_raise(db, exc)
    log_call(
        db,
        model=res.model,
        input_tokens=res.input_tokens,
        output_tokens=res.output_tokens,
        cost_usd=res.cost_usd,
        fallback_used=res.fallback_used,
        latency_ms=res.latency_ms,
    )
    return ReviewPRResponse(
        from_version=res.from_version,
        to_version=res.to_version,
        summary=res.summary,
        approved=res.approved,
        comments=[PRReviewComment(**c) for c in res.comments],
        citations=res.citations,
        model=res.model,
        fallback_used=res.fallback_used,
    )


@app.get("/versions")
def versions(settings: SettingsDep) -> VersionsResponse:
    """List supported Spring Boot versions and indexed pgvector chunk counts."""
    supported = ["2.7", "3.3", "3.5"]
    try:
        rows = get_version_stats(settings.database_url)
        return VersionsResponse(
            supported_versions=supported,
            vector_db_ready=True,
            indexed=[VersionStats(**r) for r in rows],
        )
    except Exception:
        return VersionsResponse(
            supported_versions=supported,
            vector_db_ready=False,
            indexed=[],
        )


@app.get("/usage")
def usage(settings: SettingsDep) -> UsageResponse:
    data = get_usage(settings.usage_db_path)
    by_model = [ModelUsage(**entry) for entry in data["by_model"]]
    return UsageResponse(
        total_calls=data["total_calls"],
        total_input_tokens=data["total_input_tokens"],
        total_output_tokens=data["total_output_tokens"],
        total_cost_usd=data["total_cost_usd"],
        fallback_calls=data["fallback_calls"],
        by_model=by_model,
    )
