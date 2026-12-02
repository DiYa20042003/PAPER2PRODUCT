"""M5 planner tests: verbatim evidence, setup checks, blockers."""

from __future__ import annotations

from sqlalchemy import select

from app.models import Paper, PaperSection
from app.models import ReproductionPlan as ReproductionPlanRow
from app.reproduction_planner import (
    ReproductionPlan,
    _find_evidence,
    build_setup_checks,
    collect_evidence,
    create_reproduction_plan,
    planned_experiment,
)
from tests.conftest import LENET_FIXTURE_TEXT


def fixture_sections() -> list[PaperSection]:
    return [
        PaperSection(id=5, paper_id=1, heading="III. RESULTS", content=LENET_FIXTURE_TEXT, page_start=11, page_end=18)
    ]


def test_evidence_is_an_exact_excerpt_with_full_sentence() -> None:
    section = PaperSection(
        id=17,
        heading="Results",
        content="Fig. 7 shows examples. When distorted data were used for training, the test error rate "
        "dropped to 0.8% (from 0.95% without deformation). The same training parameters were used.",
    )
    evidence = _find_evidence([section], "When distorted data were used", exact_sentence=True)
    assert evidence is not None
    assert evidence.quote.startswith("When distorted data were used")
    assert evidence.quote.endswith("without deformation).")
    assert evidence.quote in section.content


def test_setup_checks_list_the_expected_differences() -> None:
    evidence = collect_evidence(fixture_sections())
    checks = {c.dimension: c for c in build_setup_checks(evidence, planned_experiment())}
    assert checks["Dataset"].matches is True
    assert checks["Input size"].matches is False
    assert checks["Activation"].ours == "ReLU" and checks["Activation"].matches is False
    assert checks["Output layer"].matches is False
    assert checks["Training procedure"].matches is False
    assert checks["Training distortions (standard-training claim)"].matches is True
    distorted = checks["Training distortions (distorted-data claim)"]
    assert distorted.matches is False and distorted.claim_defining and distorted.applies_to == "distorted"
    for item in checks.values():
        for quote in item.evidence:
            assert " ".join(quote.quote.split()) in " ".join(LENET_FIXTURE_TEXT.split())


def test_subset_run_counts_are_a_dataset_difference() -> None:
    evidence = collect_evidence(fixture_sections())
    checks = {c.dimension: c for c in build_setup_checks(evidence, planned_experiment(), (256, 128))}
    assert checks["Dataset"].matches is False
    checks = {c.dimension: c for c in build_setup_checks(evidence, planned_experiment(), (60000, 10000))}
    assert checks["Dataset"].matches is True


def test_missing_evidence_is_not_identified_not_invented(session_factory) -> None:
    with session_factory() as session:
        paper = Paper(title="MNIST note", source="test")
        paper.sections = [PaperSection(heading="Body", content="We report results on MNIST digits.")]
        session.add(paper)
        session.commit()
        paper_id = paper.id

    plan = create_reproduction_plan(session_factory, paper_id)

    assert ReproductionPlan.model_validate(plan)
    assert plan["status"] == "READY"
    assert plan["reference_claims"] == []
    assert all(c["matches"] is None for c in plan["setup_checks"])
    assert all(c["paper"] == "Not identified in the paper" for c in plan["setup_checks"])


def test_plan_is_blocked_when_paper_has_no_mnist_experiment(session_factory) -> None:
    with session_factory() as session:
        paper = Paper(title="Text classification", source="test")
        paper.sections = [PaperSection(heading="Body", content="We classify reviews with an RNN.")]
        session.add(paper)
        session.commit()
        paper_id = paper.id

    plan = create_reproduction_plan(session_factory, paper_id)

    assert plan["status"] == "BLOCKED"
    assert plan["blockers"]
    with session_factory() as session:
        stored = session.scalar(select(ReproductionPlanRow).where(ReproductionPlanRow.id == plan["plan_id"]))
        assert stored is not None and stored.status == "BLOCKED"
