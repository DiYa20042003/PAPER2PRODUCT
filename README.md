# Paper2Product: papers say it, we check it

**Paper2Product reads an ML research paper (PDF), extracts its testable claims with verbatim evidence, plans a matching experiment, runs it, and returns a verdict and score you can trace back to the exact sentence in the PDF.**

B.Tech minor project, IIIT Naya Raipur. Proof of concept: LeNet-5 on MNIST from LeCun et al. (1998), *Gradient-based learning applied to document recognition*.

![Report card](docs/endsem/screenshots/05-report-card.png)

## What it does

| Step | What happens | Where |
| --- | --- | --- |
| 1. Upload | PyMuPDF extracts pages, text and sections from the PDF | `app/paper_ingestion.py` |
| 2. Extract | Claims are extracted by Gemini (if a key is set) or by rules. A claim whose quote is not found verbatim in its section is dropped | `app/paper_analysis.py`, `app/llm_provider.py` |
| 3. Plan | The vetted LeNet-5/MNIST experiment is paired with quoted evidence: reference values, setup checks, blockers | `app/reproduction_planner.py` |
| 4. Run | Only the vetted entrypoint runs, as a background subprocess; per-epoch metrics stream into SQLite | `experiments/lenet_mnist/run.py`, `app/experiment_service.py` |
| 5. Verify | Error ⇄ accuracy are converted explicitly, the gap is computed per claim, then a status and a 60/25/15 score | `app/comparison.py`, `app/reporting.py` |

## Architecture

```mermaid
flowchart LR
    UI["Web UI<br/>(static HTML/JS + Chart.js)"] -->|REST / JSON| API["FastAPI<br/>app/api.py"]
    API --> ING["Ingestion<br/>PyMuPDF"]
    API --> EXT["Claim extractor<br/>Gemini → schema check → 3 retries<br/>or rule-based fallback"]
    EXT --> VER{"Quote found verbatim<br/>in its section?"}
    VER -- no --> DROP["dropped"]
    VER -- yes --> DB
    API --> PLAN["Planner<br/>reference claims + setup checks"]
    API -->|background task| RUN["Vetted subprocess<br/>experiments.lenet_mnist.run"]
    RUN -->|"logs, epoch metrics"| DB[("SQLite<br/>9 tables")]
    RUN --> ART["Run folder<br/>metrics.json · config.json · log.txt · model.pt"]
    RUN --> CMP["Comparator + scorer<br/>gap, status, 60/25/15 score"]
    ING --> DB
    PLAN --> DB
    CMP --> DB
    DB --> API
```

## Quickstart

Requires Python 3.10+. The first run downloads MNIST (~11 MB) through torchvision.

**Windows (PowerShell)**

```powershell
py -3.10 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python run.py            # opens http://127.0.0.1:8000
```

**Linux / macOS / Git Bash**

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
make demo                              # or: python run.py, or scripts/demo.sh
```

**Docker** (one command; data persists in a named volume)

```bash
docker compose up --build              # http://localhost:8000
```

Optional: copy `.env.example` to `.env` and set `GEMINI_API_KEY` to enable LLM extraction. Without a key every claim is labelled `rule_based` with lower confidence.

### Demo flow

1. Drag `lecun98.pdf` into the Upload step, or pick it from the library.
2. **Extract claims**, then **Create plan**, then **Start training** (full: 5 epochs on all of MNIST; quick: 1 epoch on a subset, labelled as a smoke run).
3. Watch the progress bar, the loss and accuracy curves and the log, then open **Verify**.
4. If live training is too slow, use **Load last real run**. It opens the most recent stored full run and shows a banner, "Loaded from run <id> on <date>", so it is never presented as live.

## API

Interactive docs at `/docs`. All requests and responses use Pydantic schemas. Errors are 404 (missing), 409 (wrong order, BLOCKED plan, or a run already active) or 422 (invalid input).

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness, LLM mode, counts, active run |
| POST | `/papers` | Upload a PDF (multipart), then ingest it; returns `paper_id`, title, pages, sections |
| POST | `/papers/ingest` | Ingest a local path, HTTPS URL or arXiv id |
| GET | `/papers`, `/papers/{id}` | Library and paper detail |
| POST | `/papers/{id}/analyze` | Claims with evidence, `llm`/`rule_based` mode and confidence (`{"mode": "auto" \| "rule_based"}`) |
| GET | `/papers/{id}/claims` | Stored claims |
| POST / GET | `/papers/{id}/plan` | Evidence-backed plan, setup differences and blockers |
| POST | `/papers/{id}/run` | Start training in the background (`{"mode": "full" \| "quick"}`); returns `run_id` |
| GET | `/runs`, `/runs/{id}` | Past runs; status (queued/running/done/failed), per-epoch metrics, progress, logs |
| GET | `/runs/{id}/artifacts/{file}` | `metrics.json`, `config.json`, `log.txt`, `model.pt` |
| GET | `/papers/{id}/report` | Verdict, per-claim comparison, score breakdown, evidence, artefact links |
| GET | `/papers/{id}/report.md`, `.html` | Downloadable Markdown and printable HTML (print to PDF) report |

## Honesty rules

1. **Real metrics only.** No hard-coded, mocked or invented numbers in code, UI, README or demo data. Every number comes from a run's `metrics.json` or a quoted PDF sentence.
2. **References come from the PDF text.** If no test-error value is quoted, the verdict is `REFERENCE_UNAVAILABLE` with lower confidence and no score. Nothing is filled in from memory.
3. **Explicit conversion.** `accuracy = 1 − error% / 100` and `error = 1 − accuracy`, shown in the UI and covered by tests.
4. **Only vetted code runs.** The API only ever executes `experiments.lenet_mnist.run` as a subprocess with validated arguments. Generated text is never executed.
5. **Tests before milestones.** One commit per milestone; see [docs/PROGRESS.md](docs/PROGRESS.md).

## How the verdict is computed

For each reference claim parsed from the PDF:

- `gap = |(1 − measured_accuracy) − reference_error|`, reported in percentage points (pp)
- Status:
  - `SETUP_MISMATCH` if a claim-defining condition differs (for example, the claim used distorted training data and our run did not).
  - Otherwise `REPRODUCED` if every known setup check matches and the gap ≤ 0.5 pp.
  - Otherwise `PARTIALLY_REPRODUCED` if the gap ≤ 2 pp.
  - Otherwise `NOT_REPRODUCED`.
- `score = 60 × metric + 25 × setup + 15 × evidence`, where:
  - metric = `max(0, 1 − gap / 2 pp)`
  - setup = matched / known setup checks for that claim
  - evidence = mean(fraction of quotes verified verbatim, extraction confidence: 0.75 for LLM, 0.35 for rules)
- Confidence: high (evidence ≥ 0.8), medium (≥ 0.5), otherwise lower.

All thresholds and weights live in `backend/app/config.py`.

## Results (real run, 2026-12-02)

Full pipeline through the API on the real PDF: 5 epochs, all 60,000/10,000 MNIST images, CPU only (Intel Core i5-8250U), 335.8 s of training.
Details, per-epoch table and curves: [docs/endsem/results.md](docs/endsem/results.md).

| Claim quoted from the PDF (§III) | Paper error → accuracy | Our accuracy → error | Gap | Status | Score |
| --- | --- | --- | --- | --- | --- |
| Standard training: "…stabilizes … at 0.95%." | 0.95% → 99.05% | 98.56% → 1.44% | 0.49 pp | Partially reproduced | **62.57** (45.30 + 7.14 + 10.13) |
| Distorted training data: "…dropped to 0.8%…" | 0.8% → 99.20% | 98.56% → 1.44% | 0.64 pp | Setup mismatch (our run has no distortions) | 54.50 |

Extraction ran in `rule_based` mode (120 verified facts, 0 dropped; 8/8 evidence quotes verified). LLM mode was **not run**: no Gemini key was available on the build machine.

![Accuracy per epoch](docs/endsem/curves/accuracy.png)

### Screenshots

| Upload | Claims | Plan |
| --- | --- | --- |
| ![Upload](docs/endsem/screenshots/01-upload.png) | ![Claims](docs/endsem/screenshots/02-claims.png) | ![Plan](docs/endsem/screenshots/03-plan.png) |
| **Run** | **Verify** | |
| ![Run](docs/endsem/screenshots/04-run.png) | ![Report](docs/endsem/screenshots/05-report-card.png) | |


## Project layout

```
run.py                      one-command launcher (API + UI)
backend/app/                FastAPI app, services, config, static UI
backend/experiments/lenet_mnist/   the only executable experiment (vetted)
backend/tests/              pytest + TestClient suite
backend/scripts/run_m9_e2e.py      end-to-end run through the live API
scripts/                    demo.sh, start.ps1, capture_screenshots.py, plot_curves.py, backup.ps1
docs/PROGRESS.md            milestone log;  docs/endsem/  results, screenshots, demo script, viva Q&A
```

## Tests and quality

```bash
pip install -r requirements-dev.txt
cd backend && python -m pytest tests -q          # or: make test / make cov
python -m ruff check backend run.py scripts && python -m ruff format --check backend run.py scripts
```

## Limitations

- The model is a **LeNet-5-style variant**, not an exact LeNet-5. It uses ReLU instead of scaled tanh, average pooling, a fully connected C3 layer, a linear 10-logit output instead of RBF units, 28×28 input instead of 32×32, Adam for 5 epochs instead of the paper's 20-pass schedule, and no distortions. Each of these is recorded as a setup difference with its PDF quote.
- The evidence anchors (which sentences describe dataset, architecture and results) are specific to the vetted LeNet-5/MNIST profile. Another MNIST paper gets "Not identified" checks; a non-MNIST paper is BLOCKED.
- Rule-based extraction is noisy and lower-confidence. Verbatim-quote validation proves that a quote exists in the PDF, not that it was interpreted correctly.
- A single run with one seed is reported; seed variance is not measured.
- The score is a transparent summary heuristic, not a statistical test. Possible explanations of a gap are listed but not proven.
- SQLite with one active run at a time; no authentication. Do not expose it to the internet.

## Future work

- Let the LLM tag reference claims and conditions, so other papers need no hand-written evidence anchors.
- More vetted experiment templates (e.g. a CIFAR-10 CNN) behind the same plan/run/verify contract.
- Multiple seeds with confidence intervals; a variant closer to LeNet-5 (tanh, 32×32 padding, RBF output).
- Better PDF table extraction for result tables.

## License

MIT, see [LICENSE](LICENSE). Chart.js (MIT) is vendored in `backend/app/static/vendor/`.
