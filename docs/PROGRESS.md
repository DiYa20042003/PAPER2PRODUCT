# Paper2Product progress

## Final summary (2026-12-02, before the end-sem evaluation)

**What was built.** A one-command web app (`python run.py`) that takes a research PDF through Upload -> Extract ->
Plan -> Run -> Verify. Highlights:

- FastAPI backend with Pydantic schemas.
- Rule-based claim extraction, with an optional Gemini path that is schema-validated, retried 3 times, then falls back
  to rules. Every claim needs a verbatim quote.
- A pre-run, evidence-backed planner.
- A background training job that runs only the vetted LeNet-5 entrypoint, with live per-epoch metrics in SQLite.
- A per-claim comparator with explicit error/accuracy conversion, `SETUP_MISMATCH` and `REFERENCE_UNAVAILABLE`
  statuses, and a 60/25/15 score.
- A static UI with live charts, a report card, Markdown/HTML report downloads, past runs and "load last real run".
- Dockerfile and compose, ruff-clean code, and central config.

**Real result (M9).** LeNet-5-style CNN, 5 epochs, full MNIST, CPU: test accuracy 98.56%, test error 1.44%.
vs 0.95%: 0.49 pp, `PARTIALLY_REPRODUCED`, 62.57/100. vs 0.8%: 0.64 pp, `SETUP_MISMATCH`, 54.50.
See `docs/endsem/results.md`.

**Tests.** `50 passed in 88.08s`; coverage 91% of `app` + `experiments` (pytest-cov). `ruff check` and
`ruff format --check` pass.

**Known limitations / not done**

- LLM (Gemini) mode was **not run**: no API key on this machine. Only rule-based results exist. The command to produce
  the LLM comparison is in `docs/endsem/results.md`.
- Dockerfile and `docker-compose.yml` are **untested**: Docker is not installed on this machine.
- CI workflow has not run on GitHub yet (unchanged status from before; now backend-only).
- The model is a LeNet-5-style variant (differences listed in every plan/report). The evidence anchors are specific to
  the LeNet-5/MNIST profile. Single seed. The score is a heuristic.
- Comparisons stored before M7 (Oct runs) use the legacy format. They are listed in Past runs, but their report view
  explains that they need a re-run.
- Local leftovers of the removed Next.js app (`frontend/node_modules` etc.) are git-ignored and can be deleted by hand.

## Final-evaluation sprint (2026-12-02)

### Step 0 audit checklist

Audit run on 2026-12-02: read every backend module, ran the existing suite
(`39 passed in 46.90s`), and ran ingest -> analyze -> plan -> compare on the real
`backend/data/papers/lecun98.pdf` against a scratch SQLite database.

**Works**

- [x] LeCun et al. (1998) PDF present at `backend/data/papers/lecun98.pdf` (git-ignored; retrieved earlier from the HAL open-archive mirror).
- [x] M1 LeNet-5-style CNN (28x28, ReLU, AvgPool, 10 logits), Adam, lr 0.001, batch 64, 5 epochs.
- [x] M2 SQLite persistence (9 tables) and per-run folder with metrics.json, config.json, log.txt, model.pt.
- [x] M3 PyMuPDF ingestion: 48 pages, 18 sections detected on the real PDF.
- [x] M4 rule-based extraction: 120 facts, 0 unsupported; both "0.95%" and "0.8%" sentences extracted verbatim. LLM path schema-validated and retried 3x.
- [x] M5/M6 produce a READY plan and a PARTIALLY_REPRODUCED verdict (score 55.43) for the earlier full run.

**Broken or inconsistent with the brief (fixed in M7)**

- [x] Planner required a *completed* run before it could produce a READY plan (brief: Plan happens before Run). Now pre-run.
- [x] Sentence-quote bug: the "0.8%" evidence started mid-sentence ("7 shows examples ...") because the sentence-boundary lookahead was cut off. Fixed and tested.
- [x] LLM failure after 3 retries raised HTTP 502 instead of falling back to rules (brief: fall back). Now falls back and records the reason.
- [x] Extraction mode was labelled with the provider name (`gemini`) instead of `llm` / `rule_based`.
- [x] Only the 0.95% claim was compared; the 0.8% (distorted data) claim was ignored.
- [x] No "reference unavailable" status: a missing reference was reported as BLOCKED.
- [x] Setup similarity was all-or-nothing (always 0 with any difference).
- [x] Per-epoch metrics only reached SQLite after the run finished; training accuracy was not recorded; no progress signal.
- [x] Test runs wrote artefacts into the real `runs/` folder (now redirected to a temp folder).
- [x] No guard against starting a second run while one is active.

**Missing (built in M7-M9 / Polish)**

- [x] Endpoints named in the brief (`POST /papers`, `/papers/{id}/run`, `GET /runs/{id}`, report with artefact links).
- [ ] Static frontend served by FastAPI (the existing Next.js 16 frontend has 18 npm advisories and is a second process).
- [ ] Markdown/HTML report download, past-runs list, "load last real run".
- [ ] Root requirements, Dockerfile, demo script, end-sem deliverables.
- [ ] Gemini key: **not configured on this machine** (`GEMINI_API_KEY` empty in `.env` and environment). LLM-mode results cannot be produced here.
- [ ] Docker: **not installed on this machine**, so the Dockerfile cannot be tested here.

### M7 - FastAPI endpoints + tests (2026-12-02)

- `backend/app/api.py` replaces `app/main.py`. Endpoints: `GET /health`, `GET/POST /papers`, `POST /papers/ingest`,
  `GET /papers/{id}`, `POST /papers/{id}/analyze`, `GET /papers/{id}/claims`, `POST|GET /papers/{id}/plan`,
  `POST /papers/{id}/run`, `GET /runs`, `GET /runs/{id}`, `GET /runs/{id}/artifacts/{file}`,
  `GET /papers/{id}/report` (+ `.md`, `.html`). Pydantic schemas for every request/response; 404/409/422 errors; CORS.
- Training runs as a FastAPI background task (thread pool); the vetted subprocess streams logs, and epoch lines are
  parsed into the `metrics` table live. `progress epoch=e/E batch=b/B` lines drive the progress bar.
- After a run completes the comparator runs automatically and stores the verdict.
- Planner: pre-run plan with reference claims parsed from quoted sentences, and per-dimension setup checks
  (dataset, input size, activation, C3 connectivity, output layer, training procedure, distortions per claim).
- Comparator: per-claim gap/status/score; new statuses `SETUP_MISMATCH` (claim-defining condition differs, e.g.
  distorted training data) and `REFERENCE_UNAVAILABLE` (no value in the PDF; no score, lower confidence).
  Setup similarity = matched / known checks for that claim.
- All config (paths, run configs, thresholds, weights) is in `backend/app/config.py`; `requirements.txt` moved to the repo root.
- Tests: **48 passed in 48.70s**. API tests use a 256/128-image, 1-epoch real run labelled as a test fixture,
  written to a temp folder; they cover the reference-unavailable, BLOCKED and 409 paths.
- Trade-off: the evidence anchors are specific to the vetted LeNet-5/MNIST profile. Another MNIST paper is planned
  with "Not identified" checks; a non-MNIST paper is BLOCKED.

### M8 - frontend + report view (2026-12-02)

- Static HTML/CSS/vanilla JS in `backend/app/static/`, served by FastAPI at `/`; Chart.js 4.4.7 (MIT) vendored
  from the npm registry so the demo works offline. One command starts everything: `python run.py`.
- 5-step stepper (Upload -> Extract -> Plan -> Run -> Verify) with deep links (`#paper=..&run=..&step=..`).
  Upload: drag-and-drop, title, page count, sections. Claims: verbatim quotes with highlighted numbers, section/pages,
  confidence and llm/rule_based badges, filters (repeated sentences from rule-based extraction are grouped).
  Plan: experiment, reference claims with conversion, setup checks with PDF quotes, blockers. Run: progress bar,
  loss/accuracy charts and epoch table updated by polling, scrolling log, friendly failure box. Verify: per-claim
  reference vs measured with error/accuracy conversion, gap in pp, status, confidence, 60/25/15 score bar,
  Markdown and printable HTML downloads, past runs from SQLite, "Load last real run" with an archive banner.
- The Next.js frontend, `stop.ps1` and the CI frontend job were removed (Next 16.4.0 had 18 npm advisories). The old UI
  is still in git history and the `v0.2-deploy` tag. Local ignored leftovers in `frontend/` (node_modules) can be deleted.
- Browser check: `scripts/capture_screenshots.py` drove the full flow in headless Edge against a scratch database
  (real PDF, quick 6,000/2,000 run) with no console errors.
- Tests: **49 passed in 71.67s** (adds a test that `/` serves the UI).

### M9 - end-to-end LeCun 1998 verified (2026-12-02)

Ran `backend/scripts/run_m9_e2e.py` against the live API (`python run.py`, real SQLite database) on
`backend/data/papers/lecun98.pdf`. Outputs: `docs/endsem/m9_rule_based/` (report.json, report.md, run.json, plan.json,
and run_artifacts/ metrics.json, config.json, log.txt; model.pt stays in the git-ignored run folder).

- Paper 4: 48 pages, 18 sections. Extraction `rule_based` (no key configured), 120 verified facts, 0 dropped.
- Plan 11 READY. Reference claims parsed from PDF quotes: 0.95% (standard training) and 0.8% (distorted data).
  Differences: input size, activation, C3 connectivity, output layer, training procedure, and distortions (0.8% claim only).
- Run `48d193c1-5ac9-47d1-9687-0ae1a2370625` (folder `20261202T164109457137Z-f4570026`): 5 epochs, 60,000/10,000 MNIST,
  CPU (Intel Core i5-8250U, 7.9 GB RAM), 335.8 s training script time (348.6 s end-to-end in the API).
  Final test accuracy 98.56%, so test error = 1 - 0.9856 = 1.44%. Seed 42 reproduced the October run's per-epoch values exactly.
- vs 0.95%: gap 0.49 pp, `PARTIALLY_REPRODUCED`, score 62.57 = 60x0.755 + 25x0.286 (2/7 checks) + 15x0.675, confidence medium.
- vs 0.8%: gap 0.64 pp, `SETUP_MISMATCH` (paper used distorted training data, our run did not), score 54.50.
- **LLM mode not run:** no Gemini key exists on this machine, so no LLM-mode result was produced or estimated.
  Command to produce it: set `GEMINI_API_KEY` in `.env`, restart, then run the script with `--extract-mode auto --out docs/endsem/m9_llm`.
- Bug found and fixed during M9: the live epoch-line regex contained a literal backspace byte instead of ``, so epoch
  metrics only reached SQLite at the end of a run (tests only checked the end state). Fixed, with a parser unit test.
- Tests: **50 passed in 43.96s**.

## History before the final-evaluation sprint

The entries below describe the earlier implementation (Next.js frontend, `/experiments` API). They are kept for the record; numbers quoted there come from runs recorded at the time.

| Milestone | Status | Evidence |
| --- | --- | --- |
| M1 — LeNet-MNIST experiment | Completed | Four pytest tests passed, including an actual 256-sample MNIST smoke run. The requested five-epoch CLI run completed on CPU with 60,000 training and 10,000 test examples. Final test accuracy: 0.9856. Run artifacts: `backend/experiments/lenet_mnist/runs/20261007T071717455463Z-011023e1` (ignored by Git). |
| M2 — Persistence and experiment orchestration | Completed | Eight backend pytest tests passed. SQLAlchemy models cover all nine requested SQLite entities. A subprocess integration test ran the actual M1 CLI, streamed stdout into database log rows, and verified terminal status, metrics, and all four artifacts; failure, timeout, stderr, and file-backed SQLite persistence are also tested. |
| M3 — Paper ingestion | Completed | Fourteen backend pytest tests passed. Retrieved the original PDF from the HAL repository mirror at `https://hal.science/hal-03926082/document`, verified its title (“Gradient-based learning applied to document recognition”), and parsed/stored 48 pages, author metadata, and 18 sections in SQLite. The PDF and database are under ignored `backend/data/`. |
| M4 — Paper understanding and claim extraction | Completed | Twenty-five backend pytest tests passed, including provider JSON-mode/retry, schema validation, exact-evidence rejection, configuration selection, and deterministic fallback coverage. No Gemini key was configured, so the real LeCun paper was analyzed with `extraction_method=rule_based`, confidence `lower` (0.35), and zero unsupported facts. Extracted verbatim MNIST dataset evidence and reported test-error evidence including 0.95% and 0.8%; no external model call was made. |
| M5 — Reproduction planning | Completed | Two planner tests and four M1 tests passed. Created a persisted READY plan from the ingested paper and the actual full MNIST run `20261007T071717455463Z-011023e1`; validated all six paper evidence excerpts against their source sections. The plan records five explicit setup/performance differences and marks unspecified original software, hardware, batch size, and code revision as “Not identified.” |
| M6 — Comparison and reproducibility scoring | Completed | Thirty-one backend pytest tests passed. The real paper’s 0.95% test-error evidence was explicitly converted to 99.05% accuracy and compared with the observed 98.56% accuracy (1.44% error): absolute error-rate gap 0.49 percentage points, relative error-rate gap 51.578947%. The result is `PARTIALLY_REPRODUCED`, score 55.43/100; six of six source quotes were verified. The report separates OBSERVED EVIDENCE from POSSIBLE EXPLANATION and does not claim causality. |
| M7 — API | Completed | Added a FastAPI service for health and pipeline status, PDF upload/local/URL/arXiv ingestion, paper detail/analysis/claims/planning, queued M1 experiment execution, paginated logs, comparisons, and paper/experiment reports. Request validation, upload size limits, CORS, and OpenAPI are covered. Full backend suite: 35 passed. Live Uvicorn checks returned HTTP 200 for `/health` and `/pipeline/status`; pipeline state came from the persisted SQLite evidence. |
| M8 — Frontend | Completed | Added the Next.js 16/React 19 dashboard with strict TypeScript, Tailwind CSS, typed calls to the actual FastAPI routes, saved-paper selection, analysis/claims, plans, experiment configuration and persisted logs/metrics, comparison/report, and API status. `npm run lint`, `npm run typecheck`, and `npm run build` pass. Browser inspection at `http://localhost:3000/` confirmed persisted paper 1, its claims and plan, completed experiment, and comparison render from the live API at `http://localhost:8000`; desktop and 390px-wide mobile layouts were checked. The dashboard uses no seeded/mock API records. |
| M9 — End-to-end workflow | Completed | Fresh live API acceptance ingested the LeCun PDF as paper 3, extracted 120 source-backed claims, created READY plan 10 with five setup differences, and completed five CPU epochs over all 60,000 training and 10,000 test MNIST examples (experiment `22884935-4589-43cc-9285-fb34407c21f3`, run `20261011T114923178504Z-197f742b`). Final test loss was 0.04388427143236622 and accuracy 98.56%; the 10×10 confusion matrix is persisted in `metrics.json`. The quoted 0.95% paper test error (section III, pages 11–18) converts to 99.05% accuracy; the observed error-rate gap is 0.49 percentage points. Verdict: `PARTIALLY_REPRODUCED`, score 55.43/100, with weights 60% metric similarity, 25% setup similarity, and 15% evidence quality. Comparison 11 and its report include “Mid-sem reproduction configuration differs from the original experimental setup.” Full backend suite: 39 passed. |

## Local deployment verification — 2026-11-03

- Added Windows `scripts/start.ps1`, `scripts/stop.ps1`, and `scripts/backup.ps1`; root `.env.example` documents API/frontend ports, frontend API URL, allowed CORS origins, and blank optional provider keys. `.env` remains ignored.
- Development launch returned HTTP 200 for `/health` and the dashboard. Custom API/frontend ports `8101`/`3101` also returned HTTP 200. CORS preflight returned HTTP 200 and `Access-Control-Allow-Origin: http://localhost:3102` for the configured origin.
- `scripts/start.ps1 -Production` successfully ran `next build`, started `next start`, and returned HTTP 200 for API health and the frontend. `scripts/stop.ps1` stopped the tracked server PIDs.
- Clean clone setup followed the README; the backend suite passed (`39 passed in 72.73s`), `scripts/start.ps1` returned HTTP 200 for both services, and `scripts/stop.ps1` stopped them. The first Next startup was stopped by its security advisory gate; retry succeeded after acknowledging the notice.
- Backup generated `local-backups/paper2product-backup-20261103-124803-e035340.zip` from committed source plus the latest completed run and SQLite database. Its printed archive listing included `local-data/paper2product.sqlite3` and `recorded-run/metrics.json`, `config.json`, and `log.txt`; `.env`, MNIST files, and model weights were not included.
- Final backend suite: 39 passed. Frontend lint and typecheck passed. Production build succeeded through the production launcher. A separate later plain `npm run build` attempt was stopped by the Next.js security advisory gate; it was not counted as a pass.
- **Deployment blocker:** Next.js 16.4.0 reported a known security vulnerability; clean-clone `npm ci` reported 18 vulnerabilities (16 moderate, 1 high, 1 critical). No dependency upgrade was performed. Do not publish this app publicly until the affected dependencies are reviewed and updated.

## Private GitHub collaboration — 2026-11-03

- Created private repository `https://github.com/DiYa20042003/PAPER2PRODUCT` and pushed `master`, the separate unmerged `security/next-upgrade` branch, and tags `v0.1-midsem` and `v0.2-deploy`. Remote tag-object hashes and peeled commit hashes matched the local refs.
- GitHub branch-protection API returned HTTP 403 with: “Upgrade to GitHub Pro or make this repository public to enable this feature.” Branch protection is not enabled.
- The collaborator was not invited through the API because that operation requires the teammate's GitHub username; an email address alone was not provided as an API invitee identifier. The repository owner can invite by email from GitHub repository Settings if the address is associated with the teammate's GitHub account.
- **Known limitation:** the current master still uses Next.js 16.4.0; clean-clone `npm ci` reported 18 npm vulnerabilities (16 moderate, 1 high, 1 critical). CI has not yet run on GitHub and remains untested. The `security/next-upgrade` branch is separate and has not been merged.

## M6 comparison policy

Rates are fractions in calculations. A paper-reported error percentage is converted by `accuracy = 1 - error_percent / 100`. `REPRODUCED` requires no recorded setup differences and an absolute error-rate gap no greater than 0.005 (0.5 percentage points); `PARTIALLY_REPRODUCED` allows a gap up to 0.02 (2 percentage points) when setup differences remain; larger gaps are `NOT_REPRODUCED`. Missing source or run evidence is `BLOCKED`, with no numeric score. The configurable 0–100 score weights metric similarity at 60%, setup similarity at 25%, and evidence quality at 15%; evidence quality is the mean of exact-source-quote coverage and the recorded extraction confidence. Callers can override the thresholds and weights, which are persisted with each score.
