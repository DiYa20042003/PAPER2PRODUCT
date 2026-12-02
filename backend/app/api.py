"""FastAPI application: Upload -> Extract -> Plan -> Run -> Verify.

The API only ever executes the vetted LeNet-5/MNIST entrypoint, as a
subprocess in a background task. Progress is streamed into SQLite and read
back by ``GET /runs/{id}``. The static frontend is served at ``/``.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import URLError

from fastapi import BackgroundTasks, Body, Depends, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import __version__
from app.api_schemas import (
    AnalysisResponse,
    AnalyzeRequest,
    ErrorResponse,
    HealthResponse,
    IngestRequest,
    PaperListResponse,
    PaperResponse,
    PlanResponse,
    ReportResponse,
    RunCreatedResponse,
    RunDetailResponse,
    RunListResponse,
    RunRequest,
)
from app.comparison import compare_reproduction
from app.config import (
    CORS_ORIGINS,
    FULL_RUN,
    MAX_PDF_BYTES,
    QUICK_RUN,
    RUN_TIMEOUT_SECONDS,
    STATIC_DIR,
    UPLOAD_DIR,
)
from app.database import SessionLocal, engine, initialize_database
from app.experiment_service import queue_m1_experiment, run_m1_experiment
from app.llm_provider import configured_provider
from app.models import (
    Claim,
    Experiment,
    ExperimentLog,
    Metric,
    Paper,
    PaperSection,
    ReproducibilityScore,
    ReproductionPlan,
)
from app.paper_analysis import analyze_paper
from app.paper_ingestion import ingest_pdf, ingest_source
from app.reporting import render_html, render_markdown
from app.reproduction_planner import create_reproduction_plan

logger = logging.getLogger("paper2product.api")
ACTIVE_STATUSES = ("QUEUED", "RUNNING")
STATUS_NAMES = {"QUEUED": "queued", "RUNNING": "running", "COMPLETED": "done", "FAILED": "failed"}
ARTIFACT_FILES = {"metrics": "metrics.json", "config": "config.json", "log": "log.txt", "model": "model.pt"}
PROGRESS_LINE = re.compile(r"progress epoch=(\d+)/(\d+) batch=(\d+)/(\d+)")
ERRORS = {404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Create tables and fail runs left active by a previous server process."""
    factory = application.dependency_overrides.get(get_session_factory, get_session_factory)()
    initialize_database(factory.kw.get("bind") or engine)
    with factory() as session:
        for experiment in session.scalars(select(Experiment).where(Experiment.status.in_(ACTIVE_STATUSES))):
            experiment.status = "FAILED"
            experiment.error = "The server restarted while this run was active."
            experiment.finished_at = datetime.now(timezone.utc)
        session.commit()
    yield


app = FastAPI(
    title="Paper2Product API",
    version=__version__,
    description="Papers say it, we check it: evidence-backed claim verification.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


def get_session_factory() -> sessionmaker[Session]:
    """Dependency returning the session factory (overridden in tests)."""
    return SessionLocal


# ----- helpers ----------------------------------------------------------------


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _get_paper(session: Session, paper_id: int) -> Paper:
    paper = session.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail=f"Paper {paper_id} was not found.")
    return paper


def _latest_plan(session: Session, paper_id: int) -> ReproductionPlan | None:
    return session.scalar(
        select(ReproductionPlan)
        .where(ReproductionPlan.paper_id == paper_id)
        .order_by(ReproductionPlan.id.desc())
        .limit(1)
    )


def _paper_payload(session: Session, paper: Paper) -> dict[str, Any]:
    sections = session.scalars(
        select(PaperSection).where(PaperSection.paper_id == paper.id).order_by(PaperSection.section_order)
    )
    metadata = json.loads(paper.metadata_json or "{}")
    plan = _latest_plan(session, paper.id)
    run = session.scalar(
        select(Experiment)
        .where(Experiment.paper_id == paper.id)
        .order_by(Experiment.started_at.desc().nulls_last(), Experiment.id.desc())
        .limit(1)
    )
    return {
        "paper_id": paper.id,
        "title": paper.title,
        "authors": json.loads(paper.authors_json or "[]"),
        "source": paper.source,
        "source_ref": paper.source_ref,
        "page_count": metadata.get("page_count"),
        "status": paper.status,
        "created_at": _iso(paper.created_at) or "",
        "sections": [
            {"id": s.id, "heading": s.heading, "page_start": s.page_start, "page_end": s.page_end} for s in sections
        ],
        "analyzed": bool(paper.understanding_json),
        "latest_plan_id": plan.id if plan else None,
        "latest_run_id": run.id if run else None,
    }


def _analysis_payload(session: Session, paper: Paper) -> dict[str, Any]:
    understanding = json.loads(paper.understanding_json or "{}")
    sections = {s.id: s for s in session.scalars(select(PaperSection).where(PaperSection.paper_id == paper.id))}
    claims = []
    for claim in session.scalars(select(Claim).where(Claim.paper_id == paper.id).order_by(Claim.id)):
        section = sections.get(claim.section_id) if claim.section_id else None
        claims.append(
            {
                "id": claim.id,
                "kind": claim.claim_type,
                "statement": claim.statement,
                "evidence_quote": claim.evidence or "",
                "section_id": claim.section_id,
                "section_heading": section.heading if section else None,
                "page_start": section.page_start if section else None,
                "page_end": section.page_end if section else None,
                "confidence": claim.confidence,
                "extraction_method": claim.extraction_method,
                "has_percentage": bool(re.search(r"\d\s?%", claim.evidence or "")),
            }
        )
    return {
        "paper_id": paper.id,
        "extraction_method": understanding.get("extraction_method", "rule_based"),
        "model": understanding.get("model"),
        "confidence_level": understanding.get("confidence_level", "lower"),
        "confidence_score": understanding.get("confidence_score", 0.0),
        "llm_fallback_reason": understanding.get("llm_fallback_reason"),
        "claims": claims,
        "unsupported_count": len(understanding.get("unsupported_facts", [])),
    }


def _plan_payload(plan: ReproductionPlan) -> dict[str, Any]:
    content = json.loads(plan.content_json)
    if "setup_checks" not in content:
        raise HTTPException(
            status_code=409,
            detail=f"Plan {plan.id} uses the legacy pre-M7 format. Create a new plan.",
        )
    content["plan_id"] = plan.id
    content.pop("evidence", None)
    return content


def _run_config(experiment: Experiment) -> dict[str, Any]:
    command = json.loads(experiment.command_json or "[]")
    options = {command[i]: command[i + 1] for i in range(len(command) - 1) if command[i].startswith("--")}
    return {
        "epochs": int(options.get("--epochs", 0)) or None,
        "batch_size": int(options.get("--batch-size", 0)) or None,
        "learning_rate": float(options["--lr"]) if "--lr" in options else None,
        "device": options.get("--device"),
        "max_train_samples": int(options["--max-train-samples"]) if "--max-train-samples" in options else None,
        "max_test_samples": int(options["--max-test-samples"]) if "--max-test-samples" in options else None,
    }


def _read_metrics_file(experiment: Experiment) -> dict[str, Any]:
    if experiment.metrics_path and Path(experiment.metrics_path).is_file():
        try:
            return json.loads(Path(experiment.metrics_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


def _run_summary(session: Session, experiment: Experiment) -> dict[str, Any]:
    config = _run_config(experiment)
    full = config["max_train_samples"] is None and config["max_test_samples"] is None
    paper = session.get(Paper, experiment.paper_id) if experiment.paper_id else None
    score = session.scalar(
        select(ReproducibilityScore)
        .where(ReproducibilityScore.experiment_id == experiment.id)
        .order_by(ReproducibilityScore.id.desc())
        .limit(1)
    )
    last_accuracy = session.scalar(
        select(Metric.value)
        .where(Metric.experiment_id == experiment.id, Metric.name == "test_accuracy")
        .order_by(Metric.epoch.desc())
        .limit(1)
    )
    duration = None
    if experiment.started_at and experiment.finished_at:
        duration = round((experiment.finished_at - experiment.started_at).total_seconds(), 1)
    return {
        "run_id": experiment.id,
        "paper_id": experiment.paper_id,
        "paper_title": paper.title if paper else None,
        "plan_id": experiment.plan_id,
        "status": STATUS_NAMES.get(experiment.status, "failed"),
        "mode": "full" if full else "quick",
        "full_dataset": full,
        "started_at": _iso(experiment.started_at),
        "finished_at": _iso(experiment.finished_at),
        "duration_seconds": duration,
        "final_test_accuracy": last_accuracy if experiment.status == "COMPLETED" else None,
        "verdict": score.status if score else None,
        "score": score.score if score else None,
        "error": experiment.error,
    }


def _artifact_links(experiment: Experiment) -> dict[str, str]:
    if not experiment.artifact_directory:
        return {}
    directory = Path(experiment.artifact_directory)
    return {
        name: f"/runs/{experiment.id}/artifacts/{filename}"
        for name, filename in ARTIFACT_FILES.items()
        if (directory / filename).is_file()
    }


def _active_run(session: Session) -> Experiment | None:
    return session.scalar(select(Experiment).where(Experiment.status.in_(ACTIVE_STATUSES)).limit(1))


def execute_run_and_compare(
    session_factory: sessionmaker,
    experiment_id: str,
    plan_id: int,
    paper_id: int,
    config: dict[str, Any],
) -> None:
    """Background job: run the vetted experiment, then compare it with the plan."""
    logger.info("run_started run_id=%s paper_id=%s plan_id=%s", experiment_id, paper_id, plan_id)
    run_m1_experiment(
        session_factory,
        experiment_id=experiment_id,
        paper_id=paper_id,
        plan_id=plan_id,
        epochs=config["epochs"],
        batch_size=config["batch_size"],
        learning_rate=config["learning_rate"],
        device=config["device"],
        max_train_samples=config["max_train_samples"],
        max_test_samples=config["max_test_samples"],
        timeout_seconds=RUN_TIMEOUT_SECONDS,
    )
    with session_factory() as session:
        experiment = session.get(Experiment, experiment_id)
        status = experiment.status if experiment else "MISSING"
    logger.info("run_finished run_id=%s status=%s", experiment_id, status)
    if status == "COMPLETED":
        report = compare_reproduction(session_factory, plan_id, experiment_id=experiment_id)
        logger.info("comparison_saved run_id=%s verdict=%s score=%s", experiment_id, report["status"], report["score"])


def _build_report(session: Session, paper_id: int, run_id: str | None) -> dict[str, Any]:
    paper = _get_paper(session, paper_id)
    query = (
        select(ReproducibilityScore, Experiment)
        .join(Experiment, Experiment.id == ReproducibilityScore.experiment_id)
        .where(Experiment.paper_id == paper_id)
        .order_by(ReproducibilityScore.id.desc())
    )
    if run_id is not None:
        query = query.where(Experiment.id == run_id)
    row = next(
        (
            (score, experiment)
            for score, experiment in session.execute(query)
            if "measured" in json.loads(score.explanation_json)
        ),
        None,
    )
    if row is None:
        legacy = session.execute(query.limit(1)).first()
        detail = (
            "This run was scored by the pre-M7 comparator (legacy format). Run the pipeline again for a per-claim report."
            if legacy
            else "No completed run has been compared for this paper yet. Run the experiment first."
        )
        raise HTTPException(status_code=409, detail=detail)
    score, experiment = row
    comparison = json.loads(score.explanation_json)
    plan_row = session.get(ReproductionPlan, comparison["plan_id"])
    plan = _plan_payload(plan_row) if plan_row else {}
    analysis = _analysis_payload(session, paper)
    paper_info = _paper_payload(session, paper)
    return {
        "paper": {k: paper_info[k] for k in ("paper_id", "title", "authors", "page_count", "source_ref")},
        "extraction": {
            "method": analysis["extraction_method"],
            "model": analysis["model"],
            "confidence_level": analysis["confidence_level"],
            "confidence_score": analysis["confidence_score"],
            "claims": len(analysis["claims"]),
        },
        "plan": {
            "plan_id": plan.get("plan_id"),
            "status": plan.get("status"),
            "differences": [d["dimension"] for d in plan.get("differences", [])],
            "blockers": plan.get("blockers", []),
            "experiment": plan.get("experiment", {}),
        },
        "run": _run_summary(session, experiment),
        "artifacts": _artifact_links(experiment),
        "comparison": comparison,
        "downloads": {
            "markdown": f"/papers/{paper_id}/report.md?run_id={experiment.id}",
            "html": f"/papers/{paper_id}/report.html?run_id={experiment.id}",
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


# ----- endpoints ----------------------------------------------------------------


@app.get("/health", response_model=HealthResponse, tags=["system"])
def health(session_factory: sessionmaker[Session] = Depends(get_session_factory)) -> dict[str, Any]:
    """Liveness plus a small summary of stored state."""
    with session_factory() as session:
        active = _active_run(session)
        return {
            "status": "ok",
            "version": __version__,
            "llm_configured": configured_provider() is not None,
            "papers": session.scalar(select(func.count()).select_from(Paper)) or 0,
            "runs": session.scalar(select(func.count()).select_from(Experiment)) or 0,
            "active_run_id": active.id if active else None,
        }


@app.get("/papers", response_model=PaperListResponse, tags=["papers"])
def list_papers(session_factory: sessionmaker[Session] = Depends(get_session_factory)) -> dict[str, Any]:
    """List ingested papers, newest first."""
    with session_factory() as session:
        papers = session.scalars(select(Paper).order_by(Paper.id.desc()))
        return {"papers": [_paper_payload(session, paper) for paper in papers]}


@app.post("/papers", status_code=201, response_model=PaperResponse, responses=ERRORS, tags=["papers"])
async def upload_paper(
    file: UploadFile = File(..., description="Research paper PDF"),
    session_factory: sessionmaker[Session] = Depends(get_session_factory),
) -> dict[str, Any]:
    """Upload a PDF, parse it with PyMuPDF and return the new paper."""
    payload = await file.read(MAX_PDF_BYTES + 1)
    if len(payload) > MAX_PDF_BYTES:
        raise HTTPException(status_code=413, detail="PDF exceeds the 50 MiB upload limit.")
    if not payload.startswith(b"%PDF-"):
        raise HTTPException(status_code=422, detail="The uploaded file is not a PDF.")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    pdf_path = UPLOAD_DIR / f"{uuid.uuid4().hex}.pdf"
    pdf_path.write_bytes(payload)
    try:
        paper_id = ingest_pdf(session_factory, pdf_path, source="upload", source_ref=file.filename or pdf_path.name)
    except ValueError as error:
        pdf_path.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=str(error)) from error
    logger.info("paper_ingested paper_id=%s file=%s", paper_id, file.filename)
    with session_factory() as session:
        return _paper_payload(session, _get_paper(session, paper_id))


@app.post("/papers/ingest", status_code=201, response_model=PaperResponse, responses=ERRORS, tags=["papers"])
def ingest_paper_source(
    body: IngestRequest,
    session_factory: sessionmaker[Session] = Depends(get_session_factory),
) -> dict[str, Any]:
    """Ingest a local path, HTTPS PDF URL or arXiv identifier."""
    try:
        paper_id = ingest_source(session_factory, body.source_ref, source_type=body.source_type)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except URLError as error:
        raise HTTPException(status_code=502, detail=f"Paper download failed: {error.reason}") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    with session_factory() as session:
        return _paper_payload(session, _get_paper(session, paper_id))


@app.get("/papers/{paper_id}", response_model=PaperResponse, responses=ERRORS, tags=["papers"])
def get_paper(paper_id: int, session_factory: sessionmaker[Session] = Depends(get_session_factory)) -> dict[str, Any]:
    """Return a paper's metadata, detected sections and pipeline pointers."""
    with session_factory() as session:
        return _paper_payload(session, _get_paper(session, paper_id))


@app.post("/papers/{paper_id}/analyze", response_model=AnalysisResponse, responses=ERRORS, tags=["extract"])
def analyze(
    paper_id: int,
    body: AnalyzeRequest | None = Body(default=None),
    session_factory: sessionmaker[Session] = Depends(get_session_factory),
) -> dict[str, Any]:
    """Extract claims with verbatim evidence (LLM if configured, else rule-based)."""
    with session_factory() as session:
        _get_paper(session, paper_id)
    try:
        analyze_paper(session_factory, paper_id, mode=(body or AnalyzeRequest()).mode)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    with session_factory() as session:
        return _analysis_payload(session, _get_paper(session, paper_id))


@app.get("/papers/{paper_id}/claims", response_model=AnalysisResponse, responses=ERRORS, tags=["extract"])
def get_claims(paper_id: int, session_factory: sessionmaker[Session] = Depends(get_session_factory)) -> dict[str, Any]:
    """Return the stored claims of an analysed paper."""
    with session_factory() as session:
        paper = _get_paper(session, paper_id)
        if not paper.understanding_json:
            raise HTTPException(status_code=409, detail="This paper has not been analysed yet.")
        return _analysis_payload(session, paper)


@app.post("/papers/{paper_id}/plan", response_model=PlanResponse, responses=ERRORS, tags=["plan"])
def create_plan(paper_id: int, session_factory: sessionmaker[Session] = Depends(get_session_factory)) -> dict[str, Any]:
    """Create an evidence-backed plan; BLOCKED if the vetted runner cannot test the paper."""
    with session_factory() as session:
        paper = _get_paper(session, paper_id)
        if not paper.understanding_json:
            raise HTTPException(status_code=409, detail="Analyse the paper before planning.")
    try:
        plan = create_reproduction_plan(session_factory, paper_id)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    plan.pop("evidence", None)
    return plan


@app.get("/papers/{paper_id}/plan", response_model=PlanResponse, responses=ERRORS, tags=["plan"])
def get_plan(paper_id: int, session_factory: sessionmaker[Session] = Depends(get_session_factory)) -> dict[str, Any]:
    """Return the latest plan for a paper."""
    with session_factory() as session:
        _get_paper(session, paper_id)
        plan = _latest_plan(session, paper_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="No plan exists for this paper.")
        return _plan_payload(plan)


@app.post(
    "/papers/{paper_id}/run",
    status_code=202,
    response_model=RunCreatedResponse,
    responses=ERRORS,
    tags=["run"],
)
def start_run(
    paper_id: int,
    background_tasks: BackgroundTasks,
    body: RunRequest | None = Body(default=None),
    session_factory: sessionmaker[Session] = Depends(get_session_factory),
) -> dict[str, Any]:
    """Queue the vetted LeNet-5 run for the paper's latest READY plan."""
    mode = (body or RunRequest()).mode
    with session_factory() as session:
        _get_paper(session, paper_id)
        plan = _latest_plan(session, paper_id)
        if plan is None:
            raise HTTPException(status_code=409, detail="Create a plan before running the experiment.")
        if plan.status != "READY":
            reasons = "; ".join(json.loads(plan.content_json).get("blockers", []))
            raise HTTPException(status_code=409, detail=f"The plan is {plan.status}: {reasons}")
        active = _active_run(session)
        if active is not None:
            raise HTTPException(status_code=409, detail=f"Run {active.id} is already active. Wait for it to finish.")
        plan_id = plan.id
    config = QUICK_RUN if mode == "quick" else FULL_RUN
    run_id = queue_m1_experiment(
        session_factory,
        paper_id=paper_id,
        plan_id=plan_id,
        epochs=config["epochs"],
        batch_size=config["batch_size"],
        learning_rate=config["learning_rate"],
        device=config["device"],
        max_train_samples=config["max_train_samples"],
        max_test_samples=config["max_test_samples"],
        timeout_seconds=RUN_TIMEOUT_SECONDS,
    )
    background_tasks.add_task(execute_run_and_compare, session_factory, run_id, plan_id, paper_id, config)
    return {"run_id": run_id, "paper_id": paper_id, "plan_id": plan_id, "status": "queued", "mode": mode}


@app.get("/runs", response_model=RunListResponse, tags=["run"])
def list_runs(
    paper_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    session_factory: sessionmaker[Session] = Depends(get_session_factory),
) -> dict[str, Any]:
    """List past runs (newest first) as stored in SQLite."""
    query = select(Experiment).order_by(Experiment.started_at.desc().nulls_first(), Experiment.id.desc())
    if paper_id is not None:
        query = query.where(Experiment.paper_id == paper_id)
    with session_factory() as session:
        return {"runs": [_run_summary(session, e) for e in session.scalars(query.limit(limit))]}


@app.get("/runs/{run_id}", response_model=RunDetailResponse, responses=ERRORS, tags=["run"])
def get_run(
    run_id: str,
    after_log_id: int = Query(default=0, ge=0),
    session_factory: sessionmaker[Session] = Depends(get_session_factory),
) -> dict[str, Any]:
    """Status, per-epoch metrics so far, progress and new log lines of a run."""
    with session_factory() as session:
        experiment = session.get(Experiment, run_id)
        if experiment is None:
            raise HTTPException(status_code=404, detail=f"Run {run_id} was not found.")
        epochs: dict[int, dict[str, Any]] = {}
        for metric in session.scalars(select(Metric).where(Metric.experiment_id == run_id, Metric.epoch.is_not(None))):
            row = epochs.setdefault(
                metric.epoch,
                {
                    "epoch": metric.epoch,
                    "train_loss": None,
                    "train_accuracy": None,
                    "test_loss": None,
                    "test_accuracy": None,
                },
            )
            key = "train_loss" if metric.name == "training_loss" else metric.name
            if key in row:
                row[key] = metric.value
        logs = list(
            session.scalars(
                select(ExperimentLog)
                .where(ExperimentLog.experiment_id == run_id, ExperimentLog.id > after_log_id)
                .order_by(ExperimentLog.id)
                .limit(500)
            )
        )
        progress_log = session.scalar(
            select(ExperimentLog.message)
            .where(ExperimentLog.experiment_id == run_id, ExperimentLog.message.contains("progress epoch="))
            .order_by(ExperimentLog.id.desc())
            .limit(1)
        )
        progress = None
        match = PROGRESS_LINE.search(progress_log or "")
        if match:
            epoch, total_epochs, batch, total_batches = (int(v) for v in match.groups())
            fraction = ((epoch - 1) + batch / total_batches) / total_epochs
            if experiment.status == "COMPLETED":
                fraction = 1.0
            progress = {
                "epoch": epoch,
                "total_epochs": total_epochs,
                "batch": batch,
                "total_batches": total_batches,
                "fraction": round(fraction, 4),
            }
        metrics_file = _read_metrics_file(experiment)
        return {
            **_run_summary(session, experiment),
            "config": _run_config(experiment),
            "progress": progress,
            "epochs": [epochs[k] for k in sorted(epochs)],
            "logs": [
                {"id": log.id, "stream": log.stream, "message": log.message, "created_at": _iso(log.created_at) or ""}
                for log in logs
            ],
            "next_log_id": logs[-1].id if logs else after_log_id,
            "artifacts": _artifact_links(experiment),
            "device": metrics_file.get("device"),
        }


@app.get("/runs/{run_id}/artifacts/{filename}", responses=ERRORS, tags=["run"])
def get_artifact(
    run_id: str, filename: str, session_factory: sessionmaker[Session] = Depends(get_session_factory)
) -> FileResponse:
    """Download one of the run's artefacts (metrics.json, config.json, log.txt, model.pt)."""
    if filename not in ARTIFACT_FILES.values():
        raise HTTPException(status_code=404, detail="Unknown artefact.")
    with session_factory() as session:
        experiment = session.get(Experiment, run_id)
        if experiment is None or not experiment.artifact_directory:
            raise HTTPException(status_code=404, detail=f"Run {run_id} has no artefacts.")
        path = Path(experiment.artifact_directory) / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"{filename} was not produced by this run.")
    return FileResponse(path, filename=f"{run_id[:8]}-{filename}")


@app.get("/papers/{paper_id}/report", response_model=ReportResponse, responses=ERRORS, tags=["verify"])
def get_report(
    paper_id: int,
    run_id: str | None = None,
    session_factory: sessionmaker[Session] = Depends(get_session_factory),
) -> dict[str, Any]:
    """Final verdict, per-claim comparison, score breakdown and evidence."""
    with session_factory() as session:
        return _build_report(session, paper_id, run_id)


@app.get("/papers/{paper_id}/report.md", response_class=PlainTextResponse, responses=ERRORS, tags=["verify"])
def download_markdown(
    paper_id: int, run_id: str | None = None, session_factory: sessionmaker[Session] = Depends(get_session_factory)
) -> PlainTextResponse:
    """The report as a Markdown download."""
    with session_factory() as session:
        report = _build_report(session, paper_id, run_id)
    return PlainTextResponse(
        render_markdown(report),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="paper2product-report-{paper_id}.md"'},
    )


@app.get("/papers/{paper_id}/report.html", response_class=HTMLResponse, responses=ERRORS, tags=["verify"])
def download_html(
    paper_id: int, run_id: str | None = None, session_factory: sessionmaker[Session] = Depends(get_session_factory)
) -> HTMLResponse:
    """The report as a standalone, printable HTML page (print to PDF from the browser)."""
    with session_factory() as session:
        report = _build_report(session, paper_id, run_id)
    return HTMLResponse(render_html(report))


if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="frontend")
