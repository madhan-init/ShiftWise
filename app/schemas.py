from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str
    version: str | None = Field(
        default=None, description="Target Spring Boot version filter (e.g. '2.7', '3.3', '3.5')"
    )
    top_k: int = Field(default=5, ge=1, le=20, description="Number of context chunks to retrieve")


class AskResponse(BaseModel):
    answer: str
    model: str
    fallback_used: bool
    version: str | None = None
    citations: list[str] = Field(
        default_factory=list, description="Verified citations referenced in answer [document, Page X]"
    )


class DiffChunk(BaseModel):
    version: str
    document: str
    page: int
    heading: str | None = None
    start_line: int
    end_line: int
    content: str
    citation: str
    score: float


class DiffRequest(BaseModel):
    query: str
    from_version: str = Field(default="2.7", description="Source Spring Boot version (e.g. '2.7')")
    to_version: str = Field(default="3.3", description="Target Spring Boot version (e.g. '3.3', '3.5')")
    top_k: int = Field(default=5, ge=1, le=20, description="Number of chunks per version to compare")


class DiffResponse(BaseModel):
    query: str
    from_version: str
    to_version: str
    summary: str
    model: str
    fallback_used: bool
    from_chunks: list[DiffChunk] = Field(default_factory=list)
    to_chunks: list[DiffChunk] = Field(default_factory=list)
    from_citations: list[str] = Field(default_factory=list)
    to_citations: list[str] = Field(default_factory=list)
    unified_diff: str = ""


class ReviewPRRequest(BaseModel):
    diff: str = Field(..., min_length=1, description="Unified git diff / patch of the upgrade PR")
    from_version: str = Field(default="2.7", description="Source Spring Boot version (e.g. '2.7')")
    to_version: str = Field(default="3.3", description="Target Spring Boot version (e.g. '3.3', '3.5')")
    top_k: int = Field(default=5, ge=1, le=20, description="Number of chunks to retrieve")


class PRReviewComment(BaseModel):
    file: str
    line: int | None = None
    severity: Literal["error", "warning", "info"] = "warning"
    issue: str
    suggested_fix: str
    citations: list[str] = Field(default_factory=list)


class ReviewPRResponse(BaseModel):
    from_version: str
    to_version: str
    summary: str
    approved: bool
    comments: list[PRReviewComment] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    model: str
    fallback_used: bool


class VersionStats(BaseModel):
    version: str
    chunks: int
    documents: int


class VersionsResponse(BaseModel):
    supported_versions: list[str]
    vector_db_ready: bool
    indexed: list[VersionStats] = Field(default_factory=list)


class ModelUsage(BaseModel):
    model: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


class UsageResponse(BaseModel):
    total_calls: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    fallback_calls: int
    by_model: list[ModelUsage]
