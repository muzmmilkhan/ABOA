# Agent Evaluation Datasets

Golden datasets used by the agent eval suite (PRD section 6, LLD section 15).

| File | Purpose | Status |
|---|---|---|
| `datasets/inquiry_intents.v0.jsonl` | Intent / urgency / entity labels for the Email Agent | **21 synthetic seed rows; target 100 for Phase 0, 500 by R1** |
| `datasets/kb/` | Product knowledge documents for RAG evals | **Empty: needs real product docs (target 30)** |

## Row schema (`inquiry_intents`)

```json
{"id": "inq-001", "subject": "...", "body": "...",
 "labels": {"intent": "sales_inquiry|pricing|demo_request|support|partnership|spam|other",
            "urgency": "low|normal|high", "entities": {}},
 "source": "synthetic-seed|anonymised-real", "notes": ""}
```

## Rules

- **No real personal data.** Anonymise real emails (names, addresses, phone numbers, company names if sensitive) before adding them.
- Keep a mix of intents. Include adversarial rows (prompt injection, ambiguous intent).
- The format is validated by `apps/worker/tests/test_eval_datasets.py`.
