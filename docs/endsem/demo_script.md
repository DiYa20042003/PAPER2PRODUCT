# 5-minute demo script

**Before the viva (10 min earlier).** Open a terminal in the repository root and run
`backend\.venv\Scripts\python run.py` (or `scripts/demo.sh`). The browser opens at
http://127.0.0.1:8000. Check that the header pill reads "Rule-based mode (no LLM key)", or "LLM extraction available"
if a key was added. Keep `backend/data/papers/lecun98.pdf` ready in File Explorer.

**Fallback.** If training is too slow or anything fails, click **Load last real run**. The yellow banner states
"Loaded from run 48d193c1 on …". Say so out loud: it is the saved M9 run from SQLite, not a live run.

| Time | Click | Say |
| --- | --- | --- |
| 0:00–0:30 | (Title on screen) | "Paper2Product reads an ML paper, pulls out testable claims with the exact sentence as evidence, runs a matching experiment, and gives a verdict you can trace back to the PDF. Our test case is LeCun et al. 1998, LeNet-5 on MNIST, which reports 0.95% test error." |
| 0:30–1:00 | **1 Upload**: drag `lecun98.pdf` into the drop zone | "PyMuPDF parses it: 48 pages, 18 sections, from Introduction to References. Nothing is typed in by hand." |
| 1:00–1:45 | **Next: extract claims**, then **Extract claims**. Leave "Only claims with a % value" ticked | "Every row is a verbatim sentence from the PDF with its section and pages. Without an API key the extractor is rule-based, so it is labelled `rule_based` with lower confidence. With Gemini, the output is schema-validated and retried 3 times. Any quote that is not found word-for-word in its section is dropped, so hallucinated claims can't get through." Point at the 0.95% and 0.8% sentences. |
| 1:45–2:30 | **Next: plan**, then **Create plan** | "The plan is READY and uses the only vetted entrypoint. It found two reference claims in the text: 0.95% for standard training and 0.8% with distorted data. Each converts to accuracy explicitly: 1 − 0.95/100 = 99.05%. The setup checks are honest. We use ReLU instead of scaled tanh, no RBF output layer, 28×28 instead of 32×32, Adam for 5 epochs instead of 20 passes, and no distortions. Each difference has its PDF quote." Expand one "PDF quote". |
| 2:30–3:15 | **Next: run**, choose **Full run**, then **Start training** | "Training runs in a background thread, so the API stays responsive. Each epoch is written to SQLite and the page polls it: progress bar, loss and accuracy curves, the live log. The dashed line is the paper's value. A full run takes about 6 minutes on this CPU, so let me open the run we completed earlier." Click **Load last real run**. |
| 3:15–4:30 | **5 Verify** (from the loaded run) | "Our run reaches 98.56% test accuracy, so error = 1 − 0.9856 = 1.44%. Against 0.95% the gap is 0.49 percentage points: Partially reproduced, because the result is within 2 pp but five setup differences remain. The score is 62.57: 60% metric similarity, 25% setup similarity (2 of 7 checks match), 15% evidence quality. Against 0.8% the status is Setup mismatch, because that number needed distorted training data and we used none, so we refuse to call it a failure. Every quote is verified verbatim: 8 of 8." |
| 4:30–5:00 | **Download report (.md)**, then scroll to **Past runs** | "The report downloads as Markdown or printable HTML, with links to metrics.json, config.json, the log and the model. Past runs come straight from SQLite. Three rules: real metrics only, reference values only from the PDF, and only vetted code is executed. If a paper has no reported value, the verdict is 'reference unavailable', never a number from memory." |

**If asked to show robustness:** upload any non-MNIST PDF. The plan shows **BLOCKED** and "Start training" returns a
clear 409 message. The API docs are at `/docs`.
