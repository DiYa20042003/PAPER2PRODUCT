# Paper2Product verification report

**Paper:** Gradient-based learning applied to document recognition  
**Run:** `48d193c1-5ac9-47d1-9687-0ae1a2370625` (full run, finished 2026-12-02T16:46:47.015825+00:00)  
**Verdict:** Partially reproduced - score 62.57/100, confidence medium  
**Extraction:** rule_based (confidence lower, 120 claims)

## Measured result

- Test accuracy: 98.56% on 10000 test examples
- Test error: 1.44% (error = 1 - accuracy = 1 - 0.9856 = 0.0144)
- Training examples: 60000, epochs: 5, device: cpu

## Claims compared

| Claim | Paper error | Paper accuracy | Our error | Gap (pp) | Status | Score |
| --- | --- | --- | --- | --- | --- | --- |
| Standard training (no distortions) | 0.95% | 99.05% | 1.44% | 0.49 | Partially reproduced | 62.57 |
| Training with distorted data | 0.80% | 99.20% | 1.44% | 0.64 | Setup mismatch (not directly comparable) | 54.50 |

### Standard training (no distortions)

> The test error rate stabilizes after around ten passes through the training set at 0.95%.
> - *III. RESULTS AND COMPARISON WITH OTHER METHODS, pp. 11-18*

- Conversion: accuracy = 1 - 0.95% / 100 = 99.05%
- Gap is within 2 pp, but 5 setup difference(s) remain.
- Score = 60% x 0.755 (metric) + 25% x 0.286 (setup, 2/7 checks match) + 15% x 0.675 (evidence) = **62.57**
- Setup differences: Input size, Activation, C3 connectivity, Output layer, Training procedure

### Training with distorted data

> When distorted data were used for training, the test error rate dropped to 0.8% (from 0.95% without deformation).
> - *III. RESULTS AND COMPARISON WITH OTHER METHODS, pp. 11-18*

- Conversion: accuracy = 1 - 0.8% / 100 = 99.20%
- Not directly comparable: Training distortions (distorted-data claim) differ. The paper's 0.8% was measured under a condition our run does not use; the gap is shown for information only.
- Score = 60% x 0.680 (metric) + 25% x 0.143 (setup, 1/7 checks match) + 15% x 0.675 (evidence) = **54.50**
- Setup differences: Input size, Activation, C3 connectivity, Output layer, Training procedure, Training distortions (distorted-data claim)

## Verification

**Observed Evidence**

- Run 20261202T164109457137Z-f4570026 measured test accuracy 98.56% on 10000 examples, i.e. test error 1.44%.
- Standard training (no distortions): paper reports 0.95% test error (quote: “The test error rate stabilizes after around ten passes through the training set at 0.95%.”); gap 0.49 pp; PARTIALLY_REPRODUCED.
- Training with distorted data: paper reports 0.8% test error (quote: “When distorted data were used for training, the test error rate dropped to 0.8% (from 0.95% without deformation).”); gap 0.64 pp; SETUP_MISMATCH.
- 8 of 8 evidence quotes match their source sections verbatim.

**Possible Explanation**

- Input size: LeNet-5 pads 28x28 MNIST digits to 32x32; we feed 28x28 directly. This may contribute to the gap; causality is not established.
- Activation: ReLU vs scaled tanh (A=1.7159). This may contribute to the gap; causality is not established.
- C3 connectivity: Simplified, fully connected C3 layer. This may contribute to the gap; causality is not established.
- Output layer: No RBF output layer. This may contribute to the gap; causality is not established.
- Training procedure: Fewer passes and a different optimiser (Adam) than the paper. This may contribute to the gap; causality is not established.

## Run artefacts

- metrics: `/runs/48d193c1-5ac9-47d1-9687-0ae1a2370625/artifacts/metrics.json`
- config: `/runs/48d193c1-5ac9-47d1-9687-0ae1a2370625/artifacts/config.json`
- log: `/runs/48d193c1-5ac9-47d1-9687-0ae1a2370625/artifacts/log.txt`
- model: `/runs/48d193c1-5ac9-47d1-9687-0ae1a2370625/artifacts/model.pt`

_Every number above is read from the run's metrics.json or parsed from a quoted sentence of the PDF; nothing is filled in from memory._
