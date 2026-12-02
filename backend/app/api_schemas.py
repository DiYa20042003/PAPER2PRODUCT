"""Pydantic request and response schemas for the public API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    """Base model that rejects unknown request fields."""

    model_config = ConfigDict(extra="forbid")


# ----- requests -------------------------------------------------------------


class IngestRequest(StrictModel):
    source_type: Literal["local", "url", "arxiv"]
    source_ref: str = Field(min_length=1, max_length=4096)


class AnalyzeRequest(StrictModel):
    mode: Literal["auto", "rule_based"] = Field(
        default="auto",
        description="auto uses the LLM when a key is configured; rule_based never calls it.",
    )


class RunRequest(StrictModel):
    mode: Literal["full", "quick"] = Field(
        default="full",
        description="full = planned 5-epoch run on all of MNIST; quick = 1-epoch subset smoke run.",
    )


# ----- responses ------------------------------------------------------------


class ErrorResponse(BaseModel):
    detail: str


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str
    llm_configured: bool
    papers: int
    runs: int
    active_run_id: str | None


class SectionSummary(BaseModel):
    id: int
    heading: str
    page_start: int | None
    page_end: int | None


class PaperResponse(BaseModel):
    paper_id: int
    title: str
    authors: list[str]
    source: str
    source_ref: str | None
    page_count: int | None
    status: str
    created_at: str
    sections: list[SectionSummary]
    analyzed: bool
    latest_plan_id: int | None
    latest_run_id: str | None


class PaperListResponse(BaseModel):
    papers: list[PaperResponse]


class ClaimItem(BaseModel):
    id: int
    kind: str
    statement: str
    evidence_quote: str
    section_id: int | None
    section_heading: str | None
    page_start: int | None
    page_end: int | None
    confidence: float | None
    extraction_method: str
    has_percentage: bool


class AnalysisResponse(BaseModel):
    paper_id: int
    extraction_method: Literal["llm", "rule_based"]
    model: str | None
    confidence_level: str
    confidence_score: float
    llm_fallback_reason: str | None
    claims: list[ClaimItem]
    unsupported_count: int


class PlanResponse(BaseModel):
    plan_id: int
    paper_id: int
    status: Literal["READY", "BLOCKED"]
    objective: str
    experiment: dict[str, Any]
    reference_claims: list[dict[str, Any]]
    setup_checks: list[dict[str, Any]]
    differences: list[dict[str, Any]]
    blockers: list[str]
    missing_information: list[str]
    dependencies: list[str]
    created_at: str


class RunCreatedResponse(BaseModel):
    run_id: str
    paper_id: int
    plan_id: int
    status: Literal["queued", "running", "done", "failed"]
    mode: Literal["full", "quick"]


class EpochMetrics(BaseModel):
    epoch: int
    train_loss: float | None
    train_accuracy: float | None
    test_loss: float | None
    test_accuracy: float | None


class LogLine(BaseModel):
    id: int
    stream: str
    message: str
    created_at: str


class RunProgress(BaseModel):
    epoch: int
    total_epochs: int
    batch: int
    total_batches: int
    fraction: float


class RunSummary(BaseModel):
    run_id: str
    paper_id: int | None
    paper_title: str | None
    plan_id: int | None
    status: Literal["queued", "running", "done", "failed"]
    mode: Literal["full", "quick"]
    full_dataset: bool
    started_at: str | None
    finished_at: str | None
    duration_seconds: float | None
    final_test_accuracy: float | None
    verdict: str | None
    score: float | None
    error: str | None


class RunListResponse(BaseModel):
    runs: list[RunSummary]


class RunDetailResponse(RunSummary):
    config: dict[str, Any]
    progress: RunProgress | None
    epochs: list[EpochMetrics]
    logs: list[LogLine]
    next_log_id: int
    artifacts: dict[str, str]
    device: str | None


class ReportResponse(BaseModel):
    paper: dict[str, Any]
    extraction: dict[str, Any]
    plan: dict[str, Any]
    run: RunSummary
    artifacts: dict[str, str]
    comparison: dict[str, Any]
    downloads: dict[str, str]
    generated_at: str
