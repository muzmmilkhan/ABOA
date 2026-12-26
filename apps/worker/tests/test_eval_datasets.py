"""Validate golden eval datasets so they stay well-formed as they grow."""

import json
from pathlib import Path

DATASET = Path(__file__).resolve().parents[3] / "evals/datasets/inquiry_intents.v0.jsonl"
INTENTS = {"sales_inquiry", "pricing", "demo_request", "support", "partnership", "spam", "other"}
URGENCIES = {"low", "normal", "high"}


def _rows() -> list[dict[str, object]]:
    return [json.loads(line) for line in DATASET.read_text().splitlines() if line.strip()]


def test_rows_match_schema() -> None:
    rows = _rows()
    assert rows, "dataset is empty"
    for row in rows:
        labels = row["labels"]
        assert isinstance(labels, dict)
        assert labels["intent"] in INTENTS, row["id"]
        assert labels["urgency"] in URGENCIES, row["id"]
        assert isinstance(labels["entities"], dict), row["id"]
        assert row["subject"] and row["body"], row["id"]


def test_ids_unique() -> None:
    ids = [r["id"] for r in _rows()]
    assert len(ids) == len(set(ids))


def test_every_intent_covered() -> None:
    covered = {r["labels"]["intent"] for r in _rows()}  # type: ignore[index]
    assert covered == INTENTS
