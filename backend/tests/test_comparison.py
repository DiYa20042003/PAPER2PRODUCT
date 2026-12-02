"""M6 comparison and scoring tests.

The metrics.json files written here are TEST FIXTURES with chosen accuracies so
that each status branch can be exercised deterministically.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.comparison import (
    ComparisonThresholds,
    claim_status,
    compare_reproduction,
    confidence_label,
    weighted_score,
)
from app.models import Experiment, Paper, PaperSection, ReproducibilityScore
from app.reproduction_planner import (
    SetupCheck,
    accuracy_to_error_percent,
    create_reproduction_plan,
    error_percent_to_accuracy,
    parse_test_error_percent,
)
from tests.conftest import LENET_FIXTURE_TEXT

STANDARD_QUOTE = "The test error rate stabilizes after around ten passes through the training set at 0.95%."
DISTORTED_QUOTE = (
    "When distorted data were used for training, the test error rate dropped to 0.8% "
    "(from 0.95% without deformation)."
)


def check(matches: bool | None, claim_defining: bool = False) -> SetupCheck:
    return SetupCheck(
        dimension="fixture",
        paper="p",
        ours="o",
        matches=matches,
        claim_defining=claim_defining,
        note="",
        evidence=[],
    )


def test_error_and_accuracy_are_converted_explicitly() -> None:
    assert parse_test_error_percent(STANDARD_QUOTE) == 0.95
    assert parse_test_error_percent(DISTORTED_QUOTE) == 0.8
    assert error_percent_to_accuracy(0.95) == 0.9905
    assert error_percent_to_accuracy(0.8) == 0.992
    assert accuracy_to_error_percent(0.9856) == pytest.approx(1.44)
    assert accuracy_to_error_percent(1.0) == 0
    with pytest.raises(ValueError):
        parse_test_error_percent("The network converges quickly.")
    with pytest.raises(ValueError):
        error_percent_to_accuracy(101)
    with pytest.raises(ValueError):
        accuracy_to_error_percent(1.2)


def test_thresholds_are_validated() -> None:
    assert ComparisonThresholds().metric_similarity_weight == 0.60
    with pytest.raises(ValueError, match="cannot exceed"):
        ComparisonThresholds(
            reproduced_max_error_rate_difference=0.03,
            partially_reproduced_max_error_rate_difference=0.02,
        )
    with pytest.raises(ValueError, match="sum to 1"):
        ComparisonThresholds(metric_similarity_weight=0.5, setup_similarity_weight=0.4, evidence_quality_weight=0.2)


def test_status_rules() -> None:
    policy = ComparisonThresholds()
    assert claim_status(0.001, [check(True)], policy) == "REPRODUCED"
    assert claim_status(0.001, [check(True), check(False)], policy) == "PARTIALLY_REPRODUCED"
    assert claim_status(0.019, [check(True)], policy) == "PARTIALLY_REPRODUCED"
    assert claim_status(0.021, [check(True)], policy) == "NOT_REPRODUCED"
    assert claim_status(0.0, [check(False, claim_defining=True)], policy) == "SETUP_MISMATCH"
    assert claim_status(0.001, [check(None)], policy) == "REPRODUCED"


def test_score_weights_and_confidence_buckets() -> None:
    policy = ComparisonThresholds()
    assert weighted_score(1, 1, 1, policy) == 100.0
    assert weighted_score(1, 0, 0, policy) == 60.0
    assert weighted_score(0, 1, 0, policy) == 25.0
    assert weighted_score(0, 0, 1, policy) == 15.0
    assert confidence_label(0.9) == "high"
    assert confidence_label(0.6) == "medium"
    assert confidence_label(0.2) == "lower"
    assert confidence_label(None) == "lower"


def make_fixture_paper(session_factory) -> int:
    with session_factory() as session:
        paper = Paper(
            title="LeNet fixture",
            understanding_json=json.dumps({"confidence_score": 0.35, "extraction_method": "rule_based"}),
        )
        paper.sections = [PaperSection(heading="III. RESULTS", content=LENET_FIXTURE_TEXT, page_start=1, page_end=1)]
        session.add(paper)
        session.commit()
        return paper.id


def add_fixture_run(session_factory, tmp_path, paper_id, plan_id, run_id, accuracy, started) -> None:
    run_dir = tmp_path / run_id
    run_dir.mkdir()
    (run_dir / "metrics.json").write_text(
        json.dumps(
            {
                "status": "completed",
                "run_id": run_id,
                "training_samples": 60000,
                "test_samples": 10000,
                "device": "cpu",
                "epochs": [{"epoch": 1, "test_accuracy": accuracy}],
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "config.json").write_text(json.dumps({"epochs": 5, "batch_size": 64}), encoding="utf-8")
    with session_factory() as session:
        session.add(
            Experiment(
                id=run_id,
                paper_id=paper_id,
                plan_id=plan_id,
                status="COMPLETED",
                started_at=started,
                metrics_path=str(run_dir / "metrics.json"),
                config_path=str(run_dir / "config.json"),
            )
        )
        session.commit()


def test_comparison_scores_each_claim_and_flags_distortion_mismatch(session_factory, tmp_path) -> None:
    paper_id = make_fixture_paper(session_factory)
    plan = create_reproduction_plan(session_factory, paper_id)
    assert plan["status"] == "READY"
    add_fixture_run(
        session_factory,
        tmp_path,
        paper_id,
        plan["plan_id"],
        "older-fixture",
        0.50,
        datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    add_fixture_run(
        session_factory,
        tmp_path,
        paper_id,
        plan["plan_id"],
        "fixture-run",
        0.9856,
        datetime(2026, 1, 2, tzinfo=timezone.utc),
    )

    report = compare_reproduction(session_factory, plan["plan_id"])

    assert report["experiment_id"] == "fixture-run"
    assert report["measured"]["test_error_fraction"] == 0.0144
    assert report["measured"]["test_error_percent"] == 1.44
    claims = {c["key"]: c for c in report["claims"]}
    standard, distorted = claims["standard"], claims["distorted"]
    assert standard["gap_pp"] == 0.49
    assert standard["status"] == "PARTIALLY_REPRODUCED"
    assert standard["reference"]["accuracy_percent"] == 99.05
    assert distorted["gap_pp"] == 0.64
    assert distorted["status"] == "SETUP_MISMATCH"
    assert "Training distortions (distorted-data claim)" in distorted["setup"]["claim_defining_differences"]
    assert standard["setup"]["matched"] == 2  # dataset + no distortions
    assert distorted["setup"]["matched"] == 1  # dataset only
    assert standard["score_components"]["metric_similarity"] == 0.755
    assert standard["score_components"]["evidence_quality"] == 0.675
    assert standard["score"] > distorted["score"]
    assert report["status"] == "PARTIALLY_REPRODUCED"
    assert report["confidence"] == "medium"
    with session_factory() as session:
        stored = session.scalar(select(ReproducibilityScore).where(ReproducibilityScore.id == report["comparison_id"]))
        assert stored is not None and stored.status == "PARTIALLY_REPRODUCED"
        assert json.loads(stored.explanation_json)["comparison_id"] == stored.id


def test_comparison_is_blocked_without_a_completed_run(session_factory) -> None:
    paper_id = make_fixture_paper(session_factory)
    plan = create_reproduction_plan(session_factory, paper_id)

    report = compare_reproduction(session_factory, plan["plan_id"])

    assert report["status"] == "BLOCKED"
    assert report["score"] is None
    assert any("No experiment run" in blocker for blocker in report["blockers"])
