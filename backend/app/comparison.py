"""Compare a completed run with the paper's reference claims and score it (M6).

For each reference claim parsed from the PDF:

* error rates are converted explicitly: ``error = 1 - accuracy``;
* gap = |measured_error - reference_error| (absolute, in fraction units);
* metric similarity = max(0, 1 - gap / PARTIAL_MAX_GAP);
* setup similarity = matched / known setup checks that apply to the claim;
* evidence quality = mean(exact-quote coverage, extraction confidence);
* score = 100 * (0.60 metric + 0.25 setup + 0.15 evidence).

Status per claim:

* ``SETUP_MISMATCH`` - a claim-defining condition differs (e.g. the claim used
  distorted training data and our run did not); the gap is informational;
* ``REPRODUCED`` - every known setup check matches and gap <= 0.5 pp;
* ``PARTIALLY_REPRODUCED`` - gap <= 2 pp;
* ``NOT_REPRODUCED`` - larger gaps.

When the PDF yields no reference value the verdict is ``REFERENCE_UNAVAILABLE``
(lower confidence, no score). Missing run artefacts give ``BLOCKED``.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.config import (
    CONFIDENCE_BUCKETS,
    PARTIAL_MAX_GAP,
    REPRODUCED_MAX_GAP,
    SCORE_WEIGHTS,
)
from app.models import Experiment, Paper, PaperSection, ReproducibilityScore
from app.models import ReproductionPlan as ReproductionPlanRow
from app.reproduction_planner import (
    SetupCheck,
    SourceEvidence,
    accuracy_to_error_percent,
    build_setup_checks,
)

Status = Literal[
    "REPRODUCED",
    "PARTIALLY_REPRODUCED",
    "NOT_REPRODUCED",
    "SETUP_MISMATCH",
    "REFERENCE_UNAVAILABLE",
    "BLOCKED",
]


class ComparisonThresholds(BaseModel):
    """Configurable status thresholds and score weights (fractions)."""

    model_config = ConfigDict(extra="forbid")

    reproduced_max_error_rate_difference: float = Field(default=REPRODUCED_MAX_GAP, ge=0, le=1)
    partially_reproduced_max_error_rate_difference: float = Field(
        default=PARTIAL_MAX_GAP, gt=0, le=1
    )
    metric_similarity_weight: float = Field(default=SCORE_WEIGHTS["metric"], ge=0, le=1)
    setup_similarity_weight: float = Field(default=SCORE_WEIGHTS["setup"], ge=0, le=1)
    evidence_quality_weight: float = Field(default=SCORE_WEIGHTS["evidence"], ge=0, le=1)

    @model_validator(mode="after")
    def validate_thresholds_and_weights(self) -> ComparisonThresholds:
        """Reject inverted thresholds and weights that do not sum to 1."""
        if (
            self.reproduced_max_error_rate_difference
            > self.partially_reproduced_max_error_rate_difference
        ):
            raise ValueError("reproduced threshold cannot exceed partially reproduced threshold")
        total = (
            self.metric_similarity_weight
            + self.setup_similarity_weight
            + self.evidence_quality_weight
        )
        if not math.isclose(total, 1.0, rel_tol=0, abs_tol=1e-9):
            raise ValueError("score weights must sum to 1")
        return self


def _normalize(text: str) -> str:
    return " ".join(text.split())


def _round(value: float, places: int = 8) -> float:
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def confidence_label(evidence_quality: float | None) -> str:
    """Map an evidence-quality fraction to ``high`` / ``medium`` / ``lower``."""
    if evidence_quality is None:
        return "lower"
    for label, minimum in CONFIDENCE_BUCKETS:
        if evidence_quality >= minimum:
            return label
    return "lower"


def weighted_score(
    metric: float, setup: float, evidence: float, policy: ComparisonThresholds
) -> float:
    """Return the 0-100 score, rounded half-up to two decimals."""
    total = Decimal("100") * (
        Decimal(str(policy.metric_similarity_weight)) * Decimal(str(metric))
        + Decimal(str(policy.setup_similarity_weight)) * Decimal(str(setup))
        + Decimal(str(policy.evidence_quality_weight)) * Decimal(str(evidence))
    )
    return float(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def claim_status(
    gap: float, setup_checks: list[SetupCheck], policy: ComparisonThresholds
) -> Status:
    """Decide the status for one claim from its gap and applicable setup checks."""
    if any(check.claim_defining and check.matches is False for check in setup_checks):
        return "SETUP_MISMATCH"
    all_match = all(check.matches is not False for check in setup_checks)
    if all_match and gap <= policy.reproduced_max_error_rate_difference:
        return "REPRODUCED"
    if gap <= policy.partially_reproduced_max_error_rate_difference:
        return "PARTIALLY_REPRODUCED"
    return "NOT_REPRODUCED"


def _base_report(
    plan_id: int, paper_id: int, experiment_id: str | None, policy: ComparisonThresholds
) -> dict[str, Any]:
    return {
        "comparison_id": None,
        "plan_id": plan_id,
        "paper_id": paper_id,
        "experiment_id": experiment_id,
        "status": "BLOCKED",
        "score": None,
        "confidence": "lower",
        "score_components": {"metric_similarity": None, "setup_similarity": None, "evidence_quality": None},
        "thresholds": policy.model_dump(),
        "measured": None,
        "claims": [],
        "primary_claim": None,
        "evidence_quality": None,
        "verification": {"OBSERVED EVIDENCE": [], "POSSIBLE EXPLANATION": []},
        "rationale": "",
        "blockers": [],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def _persist(
    session_factory: sessionmaker, report: dict[str, Any], plan_id: int, experiment_id: str | None
) -> dict[str, Any]:
    with session_factory() as session:
        row = ReproducibilityScore(
            plan_id=plan_id,
            experiment_id=experiment_id,
            score=report["score"],
            status=report["status"],
            explanation_json="{}",
        )
        session.add(row)
        session.flush()
        report["comparison_id"] = row.id
        row.explanation_json = json.dumps(report, ensure_ascii=False)
        session.commit()
    return report


def _blocked(
    session_factory: sessionmaker,
    report: dict[str, Any],
    blockers: list[str],
) -> dict[str, Any]:
    report["status"] = "BLOCKED"
    report["blockers"] = blockers
    report["rationale"] = "No verdict was computed because required evidence or run artefacts are unavailable."
    report["verification"]["OBSERVED EVIDENCE"] = blockers
    return _persist(session_factory, report, report["plan_id"], report["experiment_id"])


def compare_reproduction(
    session_factory: sessionmaker,
    plan_id: int,
    *,
    experiment_id: str | None = None,
    thresholds: ComparisonThresholds | None = None,
) -> dict[str, Any]:
    """Compare the run linked to ``plan_id`` with each reference claim and persist it."""
    policy = thresholds or ComparisonThresholds()
    with session_factory() as session:
        plan_row = session.get(ReproductionPlanRow, plan_id)
        if plan_row is None:
            raise LookupError(f"Reproduction plan {plan_id} was not found")
        plan = json.loads(plan_row.content_json)
        paper = session.get(Paper, plan_row.paper_id)
        sections = list(
            session.scalars(
                select(PaperSection).where(PaperSection.paper_id == plan_row.paper_id)
            )
        )
        if experiment_id is None:
            linked = session.scalar(
                select(Experiment)
                .where(Experiment.plan_id == plan_id)
                .order_by(Experiment.started_at.desc(), Experiment.id.desc())
                .limit(1)
            )
            experiment_id = linked.id if linked else None
        experiment = session.get(Experiment, experiment_id) if experiment_id else None

    report = _base_report(plan_id, plan_row.paper_id, experiment_id, policy)
    blockers: list[str] = []
    if plan_row.status != "READY":
        blockers.append(f"Reproduction plan status is {plan_row.status}, not READY.")
        blockers.extend(plan.get("blockers", []))
    if paper is None or not sections:
        blockers.append("Paper record or parsed sections are missing.")
    if experiment is None:
        blockers.append("No experiment run is linked to this plan.")
    elif experiment.status != "COMPLETED":
        blockers.append(f"The linked run is {experiment.status}, not COMPLETED.")
    metrics_path = Path(experiment.metrics_path) if experiment and experiment.metrics_path else None
    config_path = Path(experiment.config_path) if experiment and experiment.config_path else None
    if not blockers and (metrics_path is None or not metrics_path.is_file()):
        blockers.append("The run's metrics.json file is missing.")
    if blockers:
        return _blocked(session_factory, report, blockers)

    assert metrics_path is not None and paper is not None
    try:
        run_metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
        run_config = (
            json.loads(config_path.read_text(encoding="utf-8"))
            if config_path and config_path.is_file()
            else {}
        )
    except (OSError, json.JSONDecodeError) as error:
        return _blocked(session_factory, report, [f"Run artefacts could not be read: {error}"])
    epochs = run_metrics.get("epochs") or []
    accuracy = epochs[-1].get("test_accuracy") if epochs and isinstance(epochs[-1], dict) else None
    if (
        run_metrics.get("status") != "completed"
        or not isinstance(accuracy, (int, float))
        or not math.isfinite(accuracy)
        or not 0 <= accuracy <= 1
    ):
        return _blocked(
            session_factory,
            report,
            ["metrics.json does not contain a completed run with a valid final test accuracy."],
        )

    accuracy = float(accuracy)
    measured_error = _round(1 - accuracy)
    train_samples = run_metrics.get("training_samples")
    test_samples = run_metrics.get("test_samples")
    report["measured"] = {
        "run_id": run_metrics.get("run_id"),
        "metrics_path": str(metrics_path),
        "test_accuracy_fraction": accuracy,
        "test_accuracy_percent": _round(accuracy * 100, 6),
        "test_error_fraction": measured_error,
        "test_error_percent": _round(accuracy_to_error_percent(accuracy), 6),
        "conversion": f"error = 1 - accuracy = 1 - {accuracy:.4f} = {measured_error:.4f}",
        "training_samples": train_samples,
        "test_samples": test_samples,
        "epochs": len(epochs),
        "device": run_metrics.get("device", "Not identified"),
        "execution_time_seconds": run_metrics.get("execution_time_seconds"),
    }

    # Evidence quality: every quote used must still be an exact excerpt of its section.
    section_by_id = {section.id: section for section in sections}
    evidence = {key: SourceEvidence.model_validate(item) for key, item in plan.get("evidence", {}).items()}
    valid = sum(
        1
        for item in evidence.values()
        if item.section_id in section_by_id
        and _normalize(item.quote) in _normalize(section_by_id[item.section_id].content)
    )
    coverage = valid / len(evidence) if evidence else 0.0
    understanding = json.loads(paper.understanding_json) if paper.understanding_json else {}
    extraction_confidence = understanding.get("confidence_score")
    if not isinstance(extraction_confidence, (int, float)) or not math.isfinite(extraction_confidence):
        extraction_confidence = 0.0
    evidence_quality = _round(0.5 * coverage + 0.5 * float(extraction_confidence))
    report["evidence_quality"] = {
        "value": evidence_quality,
        "quote_coverage": {"valid": valid, "total": len(evidence), "fraction": _round(coverage)},
        "extraction_confidence": float(extraction_confidence),
        "extraction_method": understanding.get("extraction_method", "Not identified"),
    }

    actual_config = {**plan.get("experiment", {}), **run_config}
    counts = (
        (int(train_samples), int(test_samples))
        if isinstance(train_samples, int) and isinstance(test_samples, int)
        else None
    )
    checks = build_setup_checks(evidence, actual_config, counts)
    reference_claims = plan.get("reference_claims", [])
    if not reference_claims:
        report["status"] = "REFERENCE_UNAVAILABLE"
        report["confidence"] = "lower"
        report["rationale"] = (
            "No reported test-error value was found in the PDF text, so the measured "
            "result cannot be compared and no score is given. No value was substituted."
        )
        report["score_components"]["evidence_quality"] = evidence_quality
        report["verification"]["OBSERVED EVIDENCE"] = [
            f"Run {report['measured']['run_id']} measured test accuracy "
            f"{report['measured']['test_accuracy_percent']}% "
            f"(error {report['measured']['test_error_percent']}%).",
            "The paper text contains no quoted test-error reference.",
        ]
        return _persist(session_factory, report, plan_id, experiment_id)

    claim_reports: list[dict[str, Any]] = []
    for claim in reference_claims:
        applicable = [c for c in checks if c.applies_to in ("all", claim["key"])]
        known = [c for c in applicable if c.matches is not None]
        matched = [c for c in known if c.matches]
        setup_similarity = _round(len(matched) / len(known)) if known else 0.0
        reference_error = float(claim["error_fraction"])
        gap = _round(abs(measured_error - reference_error))
        metric_similarity = _round(max(0.0, 1 - gap / policy.partially_reproduced_max_error_rate_difference))
        status = claim_status(gap, applicable, policy)
        differences = [c.dimension for c in applicable if c.matches is False]
        decisive = [c.dimension for c in applicable if c.claim_defining and c.matches is False]
        if status == "SETUP_MISMATCH":
            rationale = (
                f"Not directly comparable: {', '.join(decisive)} differ. The paper's "
                f"{claim['error_percent']}% was measured under a condition our run does not use; "
                "the gap is shown for information only."
            )
        elif status == "REPRODUCED":
            rationale = "All known setup checks match and the gap is within the reproduced threshold."
        elif status == "PARTIALLY_REPRODUCED":
            rationale = (
                f"Gap is within {policy.partially_reproduced_max_error_rate_difference * 100:g} pp, "
                f"but {len(differences)} setup difference(s) remain."
            )
        else:
            rationale = (
                f"Gap exceeds {policy.partially_reproduced_max_error_rate_difference * 100:g} pp."
            )
        claim_reports.append(
            {
                "key": claim["key"],
                "label": claim["label"],
                "reference": {
                    "error_percent": claim["error_percent"],
                    "error_fraction": reference_error,
                    "accuracy_fraction": claim["accuracy_fraction"],
                    "accuracy_percent": _round(claim["accuracy_fraction"] * 100, 6),
                    "conversion": claim["conversion"],
                    "evidence": claim["evidence"],
                },
                "gap_fraction": gap,
                "gap_pp": _round(gap * 100, 6),
                "signed_gap_pp": _round((measured_error - reference_error) * 100, 6),
                "status": status,
                "confidence": confidence_label(evidence_quality),
                "score": weighted_score(metric_similarity, setup_similarity, evidence_quality, policy),
                "score_components": {
                    "metric_similarity": metric_similarity,
                    "setup_similarity": setup_similarity,
                    "evidence_quality": evidence_quality,
                },
                "setup": {
                    "checked": len(known),
                    "matched": len(matched),
                    "differences": differences,
                    "claim_defining_differences": decisive,
                    "checks": [c.model_dump() for c in applicable],
                },
                "rationale": rationale,
            }
        )

    primary = next((c for c in claim_reports if c["key"] == "standard"), claim_reports[0])
    report.update(
        {
            "status": primary["status"],
            "score": primary["score"],
            "confidence": primary["confidence"],
            "score_components": primary["score_components"],
            "claims": claim_reports,
            "primary_claim": primary["key"],
            "rationale": primary["rationale"],
        }
    )
    report["verification"]["OBSERVED EVIDENCE"] = [
        f"Run {report['measured']['run_id']} measured test accuracy "
        f"{report['measured']['test_accuracy_percent']}% on {test_samples} examples, "
        f"i.e. test error {report['measured']['test_error_percent']}%.",
        *(
            f"{c['label']}: paper reports {c['reference']['error_percent']}% test error "
            f"(quote: “{c['reference']['evidence']['quote']}”); gap {c['gap_pp']} pp; {c['status']}."
            for c in claim_reports
        ),
        f"{valid} of {len(evidence)} evidence quotes match their source sections verbatim.",
    ]
    report["verification"]["POSSIBLE EXPLANATION"] = [
        f"{check.dimension}: {check.note} This may contribute to the gap; causality is not established."
        for check in checks
        if check.matches is False and check.applies_to == "all"
    ]
    return _persist(session_factory, report, plan_id, experiment_id)
