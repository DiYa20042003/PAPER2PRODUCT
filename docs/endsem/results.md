# Results: LeCun et al. (1998) LeNet-5 on MNIST

All numbers below are copied from the M9 run's files in [`m9_rule_based/`](m9_rule_based/):
`run_artifacts/metrics.json`, `report.json` and `run.json`. Paper values are quoted from the PDF.

## Run identity

| Item | Value |
| --- | --- |
| Date | 2026-12-02 (started 16:40:58 UTC, finished 16:46:47 UTC) |
| Paper | *Gradient-based learning applied to document recognition* (paper id 4, 48 pages, 18 sections) |
| Run id (API) | `48d193c1-5ac9-47d1-9687-0ae1a2370625` |
| Run folder | `backend/experiments/lenet_mnist/runs/20261202T164109457137Z-f4570026` |
| Plan / extraction | Plan 11 (READY); extraction `rule_based`, 120 verified facts, 0 dropped |
| Hardware | Intel Core i5-8250U (4 cores / 8 threads), 7.9 GB RAM, CPU only (no GPU) |
| Software | Python 3.10, PyTorch 2.11.0+cpu, torchvision 0.26.0 |
| Run time | 335.8 s in the training script (`execution_time_seconds`); 348.6 s end to end in the API (includes process start and MNIST loading) |

## Experimental Results slide: "Our run" column

| | Paper (LeCun et al., 1998) | Our run |
| --- | --- | --- |
| Model | LeNet-5: 32x32 input, scaled tanh, trainable subsampling, sparse C3, RBF output | LeNet-5-style: 28x28 input, ReLU, AvgPool, full C3, Linear(84,10) |
| Data | MNIST 60,000 train / 10,000 test | torchvision MNIST 60,000 train / 10,000 test |
| Training | 20 passes, hand-tuned LR schedule (stochastic diagonal Levenberg-Marquardt) | 5 epochs, Adam lr 0.001, batch 64, seed 42 |
| Distortions | none (0.95% result) / distorted (0.8% result) | none |
| **Test error** | **0.95%** (standard) / **0.8%** (distorted data) | **1.44%** |
| **Test accuracy** | 99.05% / 99.20% (derived: 1 - error) | **98.56%** |
| Gap vs 0.95% | | **0.49 pp**, `PARTIALLY_REPRODUCED` |
| Gap vs 0.8% | | **0.64 pp**, `SETUP_MISMATCH` |
| Score | | **62.57 / 100** (primary claim), confidence medium |

Conversions (shown in the UI and report): paper `accuracy = 1 - 0.95/100 = 0.9905`; ours `error = 1 - 0.9856 = 0.0144`.

## Per-epoch metrics (metrics.json)

| Epoch | Train loss | Train acc. | Test loss | Test acc. | Test error |
| --- | --- | --- | --- | --- | --- |
| 1 | 0.3665 | 88.94% | 0.1321 | 95.87% | 4.13% |
| 2 | 0.1070 | 96.70% | 0.0700 | 97.78% | 2.22% |
| 3 | 0.0753 | 97.66% | 0.0695 | 97.75% | 2.25% |
| 4 | 0.0598 | 98.14% | 0.0473 | 98.32% | 1.68% |
| 5 | 0.0499 | 98.41% | 0.0439 | **98.56%** | **1.44%** |

Curves: [`curves/loss.png`](curves/loss.png), [`curves/accuracy.png`](curves/accuracy.png).

## Claim-by-claim verdict

| Claim (quoted from §III, pp. 11–18) | Paper | Ours | Gap | Status | Metric (60%) | Setup (25%) | Evidence (15%) | Score |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| "The test error rate stabilizes after around ten passes through the training set at 0.95%." | 0.95% | 1.44% | 0.49 pp | PARTIALLY_REPRODUCED | 0.755 → 45.30 | 2/7 = 0.286 → 7.14 | 0.675 → 10.13 | **62.57** |
| "When distorted data were used for training, the test error rate dropped to 0.8% (from 0.95% without deformation)." | 0.8% | 1.44% | 0.64 pp | SETUP_MISMATCH | 0.680 → 40.80 | 1/7 = 0.143 → 3.57 | 0.675 → 10.13 | **54.50** |

- Metric similarity = max(0, 1 − gap / 2 pp): 1 − 0.49/2 = 0.755; 1 − 0.64/2 = 0.680.
- Evidence quality = 0.5 × (8/8 quotes verified verbatim) + 0.5 × 0.35 (rule-based extraction confidence) = 0.675.
- Setup checks matched for the 0.95% claim: dataset, no distortions. Differences: input size, activation, C3 connectivity,
  output layer, training procedure. For the 0.8% claim the distortion check also differs and is claim-defining, so
  the status is `SETUP_MISMATCH`: the 0.64 pp gap is shown for information only.

## With LLM vs rule-based

| Mode | Status on this machine | Claims | Extraction confidence | Verdict / score |
| --- | --- | --- | --- | --- |
| Rule-based (no key) | **Run**: results above | 120 verified, 0 dropped | 0.35 (lower) | PARTIALLY_REPRODUCED, 62.57 |
| Gemini LLM | **Not run**: no `GEMINI_API_KEY` is configured on this machine | not measured | not measured | not measured |

No LLM result was estimated or filled in. What is known from the code (not a measurement): the gap, status and the
metric/setup components do not depend on the extraction mode, because reference values and setup checks come from
verbatim PDF anchors. Only the evidence component uses the extraction confidence, which `config.py` sets to 0.75 for
LLM output that passes schema and verbatim checks. To produce the real comparison:

```bash
# put GEMINI_API_KEY=... in .env, restart `python run.py`, then:
python backend/scripts/run_m9_e2e.py --extract-mode auto --out docs/endsem/m9_llm
```

## Reproducibility note

The same configuration and seed (42) gave identical per-epoch values in the October run
`20261011T114923178504Z-197f742b` (final test accuracy 0.9856). A second full run made the same day while capturing
the live-progress screenshot (run `97a0c6ce-b91c-4a2a-8532-75edd049a954`, scratch database) also finished at 98.56%,
`PARTIALLY_REPRODUCED`, 62.57, in 396.6 s end to end. The earlier recorded score was 55.43 under the
pre-M7 scorer (all-or-nothing setup similarity); the 62.57 here uses the graded setup similarity (2/7 checks).
