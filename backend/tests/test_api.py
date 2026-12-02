"""Endpoint tests for the M7 API (TestClient + in-memory SQLite).

Runs started here use the TINY_RUN fixture (256 train / 128 test MNIST images,
one epoch). Their numbers are real but are test fixtures, not results.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.models import Experiment
from tests.conftest import (
    LENET_FIXTURE_TEXT,
    NO_REFERENCE_FIXTURE_TEXT,
    NON_MNIST_FIXTURE_TEXT,
    make_pdf,
)


def upload(client, text: str, title: str) -> int:
    response = client.post("/papers", files={"file": ("paper.pdf", make_pdf(text, title), "application/pdf")})
    assert response.status_code == 201, response.text
    return response.json()["paper_id"]


def test_health_reports_status_and_llm_mode(api_client) -> None:
    response = api_client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["llm_configured"] is False
    assert body["active_run_id"] is None


def test_upload_returns_title_pages_and_sections(api_client) -> None:
    response = api_client.post(
        "/papers", files={"file": ("lenet.pdf", make_pdf(LENET_FIXTURE_TEXT, "LeNet fixture"), "application/pdf")}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["title"] == "LeNet fixture"
    assert body["page_count"] == 1
    assert {"ABSTRACT", "III. RESULTS"} <= {s["heading"] for s in body["sections"]}
    assert body["analyzed"] is False
    assert api_client.get(f"/papers/{body['paper_id']}").status_code == 200
    assert len(api_client.get("/papers").json()["papers"]) == 1


def test_clear_errors_for_invalid_input_and_wrong_order(api_client) -> None:
    not_pdf = api_client.post("/papers", files={"file": ("x.pdf", b"hello", "application/pdf")})
    assert not_pdf.status_code == 422
    assert api_client.get("/papers/999").status_code == 404
    assert api_client.post("/papers/999/analyze").status_code == 404
    assert api_client.get("/runs/does-not-exist").status_code == 404
    paper_id = upload(api_client, LENET_FIXTURE_TEXT, "LeNet fixture")
    assert api_client.post(f"/papers/{paper_id}/analyze", json={"mode": "magic"}).status_code == 422
    assert api_client.get(f"/papers/{paper_id}/claims").status_code == 409
    assert api_client.post(f"/papers/{paper_id}/plan").status_code == 409
    assert api_client.post(f"/papers/{paper_id}/run").status_code == 409
    assert api_client.get(f"/papers/{paper_id}/report").status_code == 409
    assert api_client.post(f"/papers/{paper_id}/run", json={"mode": "forever"}).status_code == 422


def test_end_to_end_lenet_fixture_compares_both_reference_claims(api_client) -> None:
    paper_id = upload(api_client, LENET_FIXTURE_TEXT, "LeNet fixture")

    analysis = api_client.post(f"/papers/{paper_id}/analyze", json={"mode": "auto"})
    assert analysis.status_code == 200, analysis.text
    body = analysis.json()
    assert body["extraction_method"] == "rule_based"
    assert body["confidence_level"] == "lower"
    quoted = [c for c in body["claims"] if "0.95%" in c["evidence_quote"]]
    assert quoted and quoted[0]["has_percentage"] and quoted[0]["section_heading"] == "III. RESULTS"

    plan = api_client.post(f"/papers/{paper_id}/plan")
    assert plan.status_code == 200, plan.text
    plan_body = plan.json()
    assert plan_body["status"] == "READY"
    references = {c["key"]: c for c in plan_body["reference_claims"]}
    assert references["standard"]["error_percent"] == 0.95
    assert references["standard"]["accuracy_fraction"] == 0.9905
    assert references["distorted"]["error_percent"] == 0.8
    differences = {d["dimension"] for d in plan_body["differences"]}
    assert {"Activation", "Output layer", "Training distortions (distorted-data claim)"} <= differences
    assert "Dataset" not in differences

    started = api_client.post(f"/papers/{paper_id}/run", json={"mode": "quick"})
    assert started.status_code == 202, started.text
    run_id = started.json()["run_id"]

    run = api_client.get(f"/runs/{run_id}")
    assert run.status_code == 200
    run_body = run.json()
    assert run_body["status"] == "done", run_body["error"]
    assert run_body["mode"] == "quick" and run_body["full_dataset"] is False
    assert len(run_body["epochs"]) == 1
    epoch = run_body["epochs"][0]
    assert 0 <= epoch["test_accuracy"] <= 1 and epoch["train_loss"] > 0
    assert epoch["train_accuracy"] is not None
    assert run_body["progress"]["fraction"] == 1.0
    assert any("epoch=1/1" in line["message"] for line in run_body["logs"])
    assert {"metrics", "config", "log"} <= set(run_body["artifacts"])
    assert api_client.get(run_body["artifacts"]["metrics"]).status_code == 200
    later = api_client.get(f"/runs/{run_id}", params={"after_log_id": run_body["next_log_id"]})
    assert later.json()["logs"] == []

    report = api_client.get(f"/papers/{paper_id}/report")
    assert report.status_code == 200, report.text
    comparison = report.json()["comparison"]
    measured = comparison["measured"]
    assert measured["test_error_fraction"] == round(1 - measured["test_accuracy_fraction"], 8)
    claims = {c["key"]: c for c in comparison["claims"]}
    assert claims["distorted"]["status"] == "SETUP_MISMATCH"
    assert claims["standard"]["status"] in {"PARTIALLY_REPRODUCED", "NOT_REPRODUCED"}
    assert "Dataset" in claims["standard"]["setup"]["differences"]  # subset run
    assert comparison["status"] == claims["standard"]["status"]
    assert comparison["primary_claim"] == "standard"
    expected_gap = abs(measured["test_error_fraction"] - 0.0095) * 100
    assert abs(claims["standard"]["gap_pp"] - expected_gap) < 1e-6

    markdown = api_client.get(f"/papers/{paper_id}/report.md")
    assert markdown.status_code == 200
    assert "# Paper2Product verification report" in markdown.text
    assert "test error rate stabilizes" in markdown.text
    html = api_client.get(f"/papers/{paper_id}/report.html")
    assert html.status_code == 200 and "<table>" in html.text

    runs = api_client.get("/runs").json()["runs"]
    assert runs[0]["run_id"] == run_id
    assert runs[0]["verdict"] == comparison["status"]


def test_reference_unavailable_when_pdf_reports_no_error_value(api_client) -> None:
    paper_id = upload(api_client, NO_REFERENCE_FIXTURE_TEXT, "No-reference fixture")
    assert api_client.post(f"/papers/{paper_id}/analyze").status_code == 200
    plan = api_client.post(f"/papers/{paper_id}/plan").json()
    assert plan["status"] == "READY"
    assert plan["reference_claims"] == []
    assert any("REFERENCE_UNAVAILABLE" in item for item in plan["missing_information"])

    run_id = api_client.post(f"/papers/{paper_id}/run", json={"mode": "quick"}).json()["run_id"]
    assert api_client.get(f"/runs/{run_id}").json()["status"] == "done"

    comparison = api_client.get(f"/papers/{paper_id}/report").json()["comparison"]
    assert comparison["status"] == "REFERENCE_UNAVAILABLE"
    assert comparison["score"] is None
    assert comparison["confidence"] == "lower"
    assert comparison["claims"] == []
    assert comparison["measured"]["test_accuracy_fraction"] is not None


def test_blocked_plan_for_non_mnist_paper_refuses_to_run(api_client) -> None:
    paper_id = upload(api_client, NON_MNIST_FIXTURE_TEXT, "Non-MNIST fixture")
    assert api_client.post(f"/papers/{paper_id}/analyze").status_code == 200
    plan = api_client.post(f"/papers/{paper_id}/plan").json()
    assert plan["status"] == "BLOCKED"
    assert any("MNIST" in blocker for blocker in plan["blockers"])
    response = api_client.post(f"/papers/{paper_id}/run")
    assert response.status_code == 409
    assert "BLOCKED" in response.json()["detail"]


def test_second_run_is_rejected_while_one_is_active(api_client, session_factory) -> None:
    paper_id = upload(api_client, LENET_FIXTURE_TEXT, "LeNet fixture")
    api_client.post(f"/papers/{paper_id}/analyze")
    api_client.post(f"/papers/{paper_id}/plan")
    with session_factory() as session:
        session.add(
            Experiment(id="active-fixture", paper_id=paper_id, status="RUNNING", started_at=datetime.now(timezone.utc))
        )
        session.commit()
    response = api_client.post(f"/papers/{paper_id}/run")
    assert response.status_code == 409
    assert "already active" in response.json()["detail"]
    assert api_client.get("/health").json()["active_run_id"] == "active-fixture"


def test_openapi_and_cors(api_client) -> None:
    paths = set(api_client.get("/openapi.json").json()["paths"])
    assert {
        "/health",
        "/papers",
        "/papers/{paper_id}/analyze",
        "/papers/{paper_id}/plan",
        "/papers/{paper_id}/run",
        "/runs/{run_id}",
        "/papers/{paper_id}/report",
    } <= paths
    preflight = api_client.options(
        "/papers",
        headers={"Origin": "http://localhost:8000", "Access-Control-Request-Method": "POST"},
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "http://localhost:8000"


def test_frontend_is_served_at_root(api_client) -> None:
    page = api_client.get("/")
    assert page.status_code == 200
    assert "Paper2Product" in page.text and "papers say it, we check it" in page.text
    assert api_client.get("/app.js").status_code == 200
    assert api_client.get("/vendor/chart.umd.min.js").status_code == 200
