"""Shared pytest fixtures.

TEST FIXTURES ONLY: the PDFs below are generated in memory and quote a few
sentences in the style of LeCun et al. (1998) so that the pipeline can be
exercised without the real paper. Runs started by tests use tiny MNIST subsets
and are written to a temporary directory; they are never shown as real results.
"""

from __future__ import annotations

from collections.abc import Iterator

import fitz
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import api, llm_provider
from app.database import initialize_database

LENET_FIXTURE_TEXT = (
    "Gradient-based learning applied to document recognition\n"
    "ABSTRACT\n"
    "The resulting database was called the modified NIST, or MNIST, dataset.\n"
    "II. CONVOLUTIONAL NEURAL NETWORKS\n"
    "The input is a 32 32 pixel image.\n"
    "The squashing function is a scaled hyperbolic tangent.\n"
    "Table 1 shows the set of S2 feature maps combined by each C3 feature map.\n"
    "Finally, the output layer is composed of Euclidean RBF units, one for each class.\n"
    "III. RESULTS\n"
    "The regular database (60 000 training examples, 10 000 test examples) is available.\n"
    "Twenty iterations through the entire training data were performed for each session.\n"
    "The test error rate stabilizes after around ten passes through the training set at 0.95%.\n"
    "When distorted data were used for training, the test error rate dropped to 0.8% "
    "(from 0.95% without deformation).\n"
)
NO_REFERENCE_FIXTURE_TEXT = (
    "A study of digit classifiers\n"
    "ABSTRACT\n"
    "We train a convolutional network on the MNIST dataset of handwritten digits.\n"
    "RESULTS\n"
    "The network converges quickly and the learned filters resemble stroke detectors.\n"
)
NON_MNIST_FIXTURE_TEXT = (
    "Sentiment analysis of product reviews\n"
    "ABSTRACT\n"
    "We classify movie reviews with a recurrent network trained on a text corpus.\n"
)
# Tiny real run used by API tests (seconds on CPU). Not a reproduction result.
TINY_RUN = {
    "epochs": 1,
    "batch_size": 64,
    "learning_rate": 0.001,
    "optimizer": "Adam",
    "device": "cpu",
    "max_train_samples": 256,
    "max_test_samples": 128,
    "seed": 42,
}


def make_pdf(text: str, title: str) -> bytes:
    """Build a one-page PDF test fixture with the given text."""
    document = fitz.open()
    page = document.new_page()
    page.insert_textbox(fitz.Rect(48, 48, 560, 800), text, fontsize=9)
    document.set_metadata({"title": title, "author": "Test Fixture"})
    payload = document.tobytes()
    document.close()
    return payload


@pytest.fixture(autouse=True)
def isolated_runs_directory(tmp_path, monkeypatch) -> None:
    """Send every test run's artefacts to a temporary folder."""
    monkeypatch.setenv("PAPER2PRODUCT_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("PAPER2PRODUCT_LLM_PROVIDER", "gemini")
    # Never pick up a real key from the developer's .env during tests.
    monkeypatch.setattr(llm_provider, "_read_dotenv_value", lambda name: None)


@pytest.fixture
def session_factory() -> Iterator[sessionmaker]:
    """An isolated in-memory SQLite database."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    initialize_database(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def api_client(session_factory, tmp_path, monkeypatch) -> Iterator[TestClient]:
    """TestClient bound to the in-memory database, with the tiny quick-run config."""
    api.app.dependency_overrides[api.get_session_factory] = lambda: session_factory
    monkeypatch.setattr(api, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(api, "QUICK_RUN", TINY_RUN)
    with TestClient(api.app) as client:
        yield client
    api.app.dependency_overrides.clear()
