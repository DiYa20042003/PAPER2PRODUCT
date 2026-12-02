# Contributing

## Get started

1. Clone the repository and follow the Quickstart in [README.md](README.md).
2. Install the dev tools: `pip install -r requirements-dev.txt`.
3. Start the app with `python run.py` (or `.\scripts\start.ps1` / `scripts/demo.sh`).

## Before opening a pull request

```bash
python -m ruff check backend run.py scripts
python -m ruff format --check backend run.py scripts
cd backend && python -m pytest tests -q
```

Tests use in-memory SQLite and write run artefacts to a temporary folder. Runs
started by tests are tiny real runs labelled as test fixtures; they are never
reported as results.

## Branches and pull requests

- Branch names: `feature/<name>`, `fix/<name>`, `docs/<name>`.
- Describe scope, tests and known limitations. Keep pull requests focused and
  do not commit local runtime files (`backend/data/`, run folders, `.env`).

## Honesty rules (non-negotiable)

1. Real metrics only: no hard-coded, mocked or invented numbers in code, UI, docs or demo data.
2. Reference values come from the PDF text. If none is found the verdict is `REFERENCE_UNAVAILABLE`; never fill one in from memory.
3. Error rate and accuracy are converted explicitly (`error = 1 - accuracy`) and covered by tests.
4. Only the vetted LeNet-5 entrypoint (`experiments.lenet_mnist.run`) is ever executed. Never run generated code.
5. Never edit recorded metrics or run folders.

Never commit `.env` or real keys; use `.env.example`.
