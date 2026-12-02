"""Evidence-backed reproduction planning (M5).

A plan is created *before* training. It pairs the vetted LeNet-5/MNIST
configuration with verbatim evidence from the paper and lists:

* reference claims - reported test-error values parsed from quoted sentences;
* setup checks - one per experimental dimension, each with the paper quote,
  our configuration and whether they match;
* blockers - conditions under which the vetted runner cannot test the paper.

Nothing here is filled in from memory: a value that is not found in the PDF
text is recorded as "Not identified" and never substituted.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.config import FULL_RUN, REQUIREMENTS_PATH, VETTED_ENTRYPOINT
from app.models import Paper, PaperSection
from app.models import ReproductionPlan as ReproductionPlanRow
from experiments.lenet_mnist.model import MODEL_SPEC

# Anchor phrases for the vetted LeNet-5/MNIST evidence profile. Each anchor is
# searched in the parsed PDF text; the quote returned is the exact text found.
# mode: "phrase" quotes only the anchor, "sentence" quotes the full sentence,
# "context" quotes a window around the anchor.
EVIDENCE_ANCHORS: dict[str, tuple[str, str]] = {
    "dataset_counts": ("60 000 training examples, 10 000 test examples", "phrase"),
    "input_size": ("The input is a 32 32 pixel image", "phrase"),
    "activation": ("The squashing function is a scaled hyperbolic tangent", "phrase"),
    "c3_connectivity": (
        "Table 1 shows the set of S2 feature maps combined by each C3 feature map",
        "phrase",
    ),
    "output_layer": (
        "the output layer is composed of Euclidean RBF units, one for each class",
        "phrase",
    ),
    "training_duration": ("Twenty iterations through the entire training data", "sentence"),
    "baseline_performance": ("test error rate stabilizes", "sentence"),
    "augmentation_performance": ("When distorted data were used for training", "sentence"),
}
SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")
TEST_ERROR_PERCENT = re.compile(r"test error rate\b[^%]*?(\d+(?:\.\d+)?)\s*%", re.IGNORECASE)
NUMBER_WORDS = {
    "ten": 10,
    "twelve": 12,
    "fifteen": 15,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
}


class SourceEvidence(BaseModel):
    """A verbatim quote from one parsed paper section."""

    model_config = ConfigDict(extra="forbid")

    section_id: int
    section_heading: str
    page_start: int | None = None
    page_end: int | None = None
    quote: str


class ReferenceClaim(BaseModel):
    """A reported test-error value parsed from a quoted sentence of the paper."""

    model_config = ConfigDict(extra="forbid")

    key: Literal["standard", "distorted"]
    label: str
    uses_distortions: bool
    error_percent: float
    error_fraction: float
    accuracy_fraction: float
    conversion: str
    evidence: SourceEvidence


class SetupCheck(BaseModel):
    """One experimental dimension compared between the paper and our run."""

    model_config = ConfigDict(extra="forbid")

    dimension: str
    paper: str
    ours: str
    matches: bool | None
    applies_to: Literal["all", "standard", "distorted"] = "all"
    claim_defining: bool = False
    note: str
    evidence: list[SourceEvidence]


class ReproductionPlan(BaseModel):
    """Persisted plan content (stored as JSON in ``reproduction_plans``)."""

    model_config = ConfigDict(extra="forbid")

    plan_id: int | None = None
    paper_id: int
    status: Literal["READY", "BLOCKED"]
    objective: str
    experiment: dict[str, Any]
    reference_claims: list[ReferenceClaim]
    setup_checks: list[SetupCheck]
    differences: list[SetupCheck]
    evidence: dict[str, SourceEvidence]
    missing_information: list[str]
    blockers: list[str]
    dependencies: list[str]
    created_at: str


def _flat_text(text: str) -> str:
    return " ".join(text.split())


def _find_evidence(
    sections: list[PaperSection],
    term: str,
    *,
    exact_phrase: bool = False,
    exact_sentence: bool = False,
) -> SourceEvidence | None:
    """Return the first verbatim occurrence of ``term`` as a quote, or ``None``."""
    for section in sections:
        flattened = _flat_text(section.content)
        match = re.search(re.escape(term), flattened, re.IGNORECASE)
        if match is None:
            continue
        if exact_phrase:
            quote = flattened[match.start() : match.end()]
        elif exact_sentence:
            # Include the first matched character so the boundary lookahead can see it.
            preceding = list(SENTENCE_BOUNDARY.finditer(flattened[: match.start() + 1]))
            start = preceding[-1].end() if preceding else 0
            following = SENTENCE_BOUNDARY.search(flattened, match.end())
            end = following.start() if following else len(flattened)
            quote = flattened[start:end].strip()
        else:
            start = max(0, match.start() - 140)
            end = min(len(flattened), match.end() + 280)
            if start:
                next_space = flattened.find(" ", start)
                start = next_space + 1 if next_space >= 0 else start
            if end < len(flattened):
                previous_space = flattened.rfind(" ", 0, end)
                end = previous_space if previous_space > match.start() else end
            quote = flattened[start:end].strip()
        return SourceEvidence(
            section_id=section.id,
            section_heading=section.heading,
            page_start=section.page_start,
            page_end=section.page_end,
            quote=quote,
        )
    return None


def collect_evidence(sections: list[PaperSection]) -> dict[str, SourceEvidence]:
    """Search every evidence anchor; anchors that are not found are omitted."""
    found: dict[str, SourceEvidence] = {}
    for key, (term, mode) in EVIDENCE_ANCHORS.items():
        item = _find_evidence(
            sections,
            term,
            exact_phrase=mode == "phrase",
            exact_sentence=mode == "sentence",
        )
        if item is not None:
            found[key] = item
    return found


def parse_test_error_percent(quote: str) -> float:
    """Parse the first ``test error rate ... X%`` value from a quote.

    Raises ``ValueError`` when the quote reports no test-error percentage.
    """
    match = TEST_ERROR_PERCENT.search(quote)
    if match is None:
        raise ValueError("The quote does not report a test error rate percentage.")
    value = float(match.group(1))
    if not 0 <= value <= 100:
        raise ValueError("Reported test error rate is outside 0-100%.")
    return value


def error_percent_to_accuracy(error_percent: float) -> float:
    """Convert a reported error percentage to an accuracy fraction (0.95 -> 0.9905)."""
    if not 0 <= error_percent <= 100:
        raise ValueError("error_percent must be within 0-100")
    return round(1 - error_percent / 100, 10)


def accuracy_to_error_percent(accuracy: float) -> float:
    """Convert an accuracy fraction to an error percentage (0.9856 -> 1.44)."""
    if not 0 <= accuracy <= 1:
        raise ValueError("accuracy must be a fraction within 0-1")
    return round((1 - accuracy) * 100, 10)


def extract_reference_claims(evidence: dict[str, SourceEvidence]) -> list[ReferenceClaim]:
    """Build reference claims only from quotes that state a test-error percentage."""
    specs = (
        ("standard", "baseline_performance", "Standard training (no distortions)", False),
        ("distorted", "augmentation_performance", "Training with distorted data", True),
    )
    claims: list[ReferenceClaim] = []
    for key, evidence_key, label, uses_distortions in specs:
        item = evidence.get(evidence_key)
        if item is None:
            continue
        try:
            error_percent = parse_test_error_percent(item.quote)
        except ValueError:
            continue
        claims.append(
            ReferenceClaim(
                key=key,
                label=label,
                uses_distortions=uses_distortions,
                error_percent=error_percent,
                error_fraction=round(error_percent / 100, 10),
                accuracy_fraction=error_percent_to_accuracy(error_percent),
                conversion=(
                    f"accuracy = 1 - {error_percent}% / 100 = "
                    f"{error_percent_to_accuracy(error_percent) * 100:.2f}%"
                ),
                evidence=item,
            )
        )
    return claims


def _paper_counts(quote: str) -> tuple[int, int] | None:
    numbers = {
        kind: int(value.replace(" ", ""))
        for value, kind in re.findall(r"(\d{1,3}(?: \d{3})*|\d+) (training|test) examples", quote)
    }
    if "training" in numbers and "test" in numbers:
        return numbers["training"], numbers["test"]
    return None


def _not_identified(dimension: str, ours: str, applies_to: str = "all") -> SetupCheck:
    return SetupCheck(
        dimension=dimension,
        paper="Not identified in the paper",
        ours=ours,
        matches=None,
        applies_to=applies_to,  # type: ignore[arg-type]
        note="No verbatim evidence was found, so this dimension is not scored.",
        evidence=[],
    )


def build_setup_checks(
    evidence: dict[str, SourceEvidence],
    config: dict[str, Any],
    sample_counts: tuple[int, int] | None = None,
) -> list[SetupCheck]:
    """Compare the paper's quoted setup with a planned or completed run configuration.

    ``sample_counts`` are the (train, test) example counts actually used by a
    completed run; when omitted the planned configuration is described.
    """
    model_spec = config.get("model_spec", MODEL_SPEC)
    layers = " ".join(model_spec.get("layers", []))
    input_shape = model_spec.get("input_shape", [1, 28, 28])
    epochs = config.get("epochs")
    optimizer = config.get("optimizer", "Adam")
    preprocessing = config.get("preprocessing", "ToTensor(); no augmentation")
    uses_distortions = "no additional augmentation" not in preprocessing and "no augmentation" not in preprocessing
    checks: list[SetupCheck] = []

    item = evidence.get("dataset_counts")
    paper_counts = _paper_counts(item.quote) if item else None
    if item is None or paper_counts is None:
        checks.append(_not_identified("Dataset", "torchvision MNIST"))
    else:
        if sample_counts is None:
            full = config.get("max_train_samples") is None and config.get("max_test_samples") is None
            ours = (
                "Full torchvision MNIST training and test splits"
                if full
                else f"MNIST subset: {config.get('max_train_samples')} train / "
                f"{config.get('max_test_samples')} test examples"
            )
            matches = full
        else:
            ours = f"torchvision MNIST: {sample_counts[0]:,} train / {sample_counts[1]:,} test examples"
            matches = tuple(sample_counts) == paper_counts
        checks.append(
            SetupCheck(
                dimension="Dataset",
                paper=f"MNIST: {paper_counts[0]:,} train / {paper_counts[1]:,} test examples",
                ours=ours,
                matches=matches,
                note="Same benchmark and split sizes."
                if matches
                else "Our run does not use the paper's full training/test split.",
                evidence=[item],
            )
        )

    item = evidence.get("input_size")
    size = re.search(r"(\d+)\s*[x×]?\s*(\d+)\s*pixel", item.quote) if item else None
    if item is None or size is None:
        checks.append(_not_identified("Input size", f"{input_shape[1]}x{input_shape[2]}"))
    else:
        paper_size = (int(size.group(1)), int(size.group(2)))
        ours_size = (int(input_shape[1]), int(input_shape[2]))
        checks.append(
            SetupCheck(
                dimension="Input size",
                paper=f"{paper_size[0]}x{paper_size[1]} (28x28 digits padded)",
                ours=f"{ours_size[0]}x{ours_size[1]} (no padding)",
                matches=paper_size == ours_size,
                note="LeNet-5 pads 28x28 MNIST digits to 32x32; we feed 28x28 directly.",
                evidence=[item],
            )
        )

    item = evidence.get("activation")
    ours_activation = "ReLU" if "ReLU" in layers else ("tanh" if "Tanh" in layers else "other")
    if item is None:
        checks.append(_not_identified("Activation", ours_activation))
    else:
        paper_activation = "scaled tanh" if "hyperbolic tangent" in item.quote else "other"
        checks.append(
            SetupCheck(
                dimension="Activation",
                paper=paper_activation,
                ours=ours_activation,
                matches=paper_activation.endswith("tanh") and ours_activation == "tanh",
                note="ReLU vs scaled tanh (A=1.7159).",
                evidence=[item],
            )
        )

    item = evidence.get("c3_connectivity")
    if item is None:
        checks.append(_not_identified("C3 connectivity", "Full Conv2d(6, 16)"))
    else:
        checks.append(
            SetupCheck(
                dimension="C3 connectivity",
                paper="Sparse S2-to-C3 connection table (Table 1)",
                ours="Every S2 map connected to every C3 map (Conv2d(6, 16))",
                matches=False,
                note="Simplified, fully connected C3 layer.",
                evidence=[item],
            )
        )

    item = evidence.get("output_layer")
    ours_output = "RBF units" if "RBF" in layers else "Linear(84, 10) logits + softmax cross-entropy"
    if item is None:
        checks.append(_not_identified("Output layer", ours_output))
    else:
        checks.append(
            SetupCheck(
                dimension="Output layer",
                paper="Euclidean RBF units, one per class",
                ours=ours_output,
                matches="RBF" in layers,
                note="No RBF output layer.",
                evidence=[item],
            )
        )

    item = evidence.get("training_duration")
    if item is None:
        checks.append(_not_identified("Training procedure", f"{epochs} epochs, {optimizer}"))
    else:
        word = re.search(r"\b(\w+) iterations through", item.quote)
        paper_epochs = NUMBER_WORDS.get(word.group(1).lower()) if word else None
        paper_text = (
            f"{paper_epochs} passes, hand-tuned global learning-rate schedule"
            if paper_epochs
            else "As quoted"
        )
        checks.append(
            SetupCheck(
                dimension="Training procedure",
                paper=paper_text,
                ours=(
                    f"{epochs} epochs, {optimizer}, lr {config.get('learning_rate')}, "
                    f"batch {config.get('batch_size')}"
                ),
                matches=paper_epochs == epochs and optimizer.lower() in item.quote.lower(),
                note="Fewer passes and a different optimiser (Adam) than the paper.",
                evidence=[item],
            )
        )

    item = evidence.get("augmentation_performance")
    ours_aug = "Distorted training data" if uses_distortions else "No distortions"
    if item is None:
        checks.append(_not_identified("Training distortions", ours_aug, "standard"))
    else:
        checks.append(
            SetupCheck(
                dimension="Training distortions (standard-training claim)",
                paper="No deformation",
                ours=ours_aug,
                matches=not uses_distortions,
                applies_to="standard",
                claim_defining=True,
                note="The standard-training claim was measured without distortions.",
                evidence=[item],
            )
        )
        checks.append(
            SetupCheck(
                dimension="Training distortions (distorted-data claim)",
                paper="Randomly distorted training images",
                ours=ours_aug,
                matches=uses_distortions,
                applies_to="distorted",
                claim_defining=True,
                note=(
                    "No distortions: the distorted-data result is not directly comparable "
                    "with our run."
                ),
                evidence=[item],
            )
        )
    return checks


def _read_requirements() -> list[str]:
    if not REQUIREMENTS_PATH.is_file():
        return []
    return [
        line.strip()
        for line in REQUIREMENTS_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith(("#", "--"))
    ]


def planned_experiment(run_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Describe the vetted experiment that the plan will execute."""
    config = {**FULL_RUN, **(run_config or {})}
    return {
        "entrypoint": VETTED_ENTRYPOINT,
        "model": MODEL_SPEC["name"],
        "model_spec": MODEL_SPEC,
        "dataset": "torchvision.datasets.MNIST",
        "preprocessing": "torchvision.transforms.ToTensor(); no additional augmentation",
        **config,
    }


def create_reproduction_plan(
    session_factory: sessionmaker,
    paper_id: int,
    *,
    run_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create and persist a pre-run reproduction plan for ``paper_id``."""
    with session_factory() as session:
        paper = session.get(Paper, paper_id)
        if paper is None:
            raise LookupError(f"Paper {paper_id} was not found")
        sections = list(
            session.scalars(
                select(PaperSection)
                .where(PaperSection.paper_id == paper_id)
                .order_by(PaperSection.section_order)
            )
        )
        if not sections:
            raise ValueError(f"Paper {paper_id} has no parsed sections")

        blockers: list[str] = []
        mentions_mnist = any("MNIST" in section.content for section in sections)
        if not mentions_mnist:
            blockers.append(
                "The paper does not describe an MNIST experiment. The only vetted "
                "entrypoint (LeNet-5 on MNIST) cannot test its claims."
            )

        evidence = collect_evidence(sections) if mentions_mnist else {}
        experiment = planned_experiment(run_config)
        reference_claims = extract_reference_claims(evidence)
        setup_checks = build_setup_checks(evidence, experiment) if mentions_mnist else []
        missing = [
            f"{label}: Not identified in the paper."
            for key, label in (
                ("dataset_counts", "Dataset split sizes"),
                ("input_size", "Input size"),
                ("activation", "Activation function"),
                ("output_layer", "Output layer"),
                ("training_duration", "Training duration"),
                ("baseline_performance", "Standard-training test error"),
                ("augmentation_performance", "Distorted-training test error"),
            )
            if mentions_mnist and key not in evidence
        ]
        if mentions_mnist and not reference_claims:
            missing.append(
                "No reported test-error value was found in the PDF text. The run can "
                "proceed, but the verdict will be REFERENCE_UNAVAILABLE."
            )
        missing += [
            "Original software and hardware: Not identified in the paper.",
            "Original mini-batch size: Not identified in the paper.",
        ]

        plan = ReproductionPlan(
            paper_id=paper_id,
            status="BLOCKED" if blockers else "READY",
            objective=(
                f"Test the MNIST test-error claims of “{paper.title}” with the vetted "
                "LeNet-5-style experiment."
            ),
            experiment=experiment,
            reference_claims=reference_claims,
            setup_checks=setup_checks,
            differences=[check for check in setup_checks if check.matches is False],
            evidence=evidence,
            missing_information=missing,
            blockers=blockers,
            dependencies=_read_requirements(),
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        row = ReproductionPlanRow(
            paper_id=paper_id,
            status=plan.status,
            content_json=plan.model_dump_json(),
            differences_json=json.dumps(
                [difference.model_dump() for difference in plan.differences],
                ensure_ascii=False,
            ),
        )
        session.add(row)
        session.commit()
        plan.plan_id = row.id
        row.content_json = plan.model_dump_json()
        session.commit()
        return plan.model_dump()
