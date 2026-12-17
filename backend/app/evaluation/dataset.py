"""Loading and checking the labelled evaluation dataset.

A dataset is a list of questions with the evidence that answers them (see ``metrics.Evidence``) or no
evidence at all (the system should refuse). The file is validated on load so a typo fails loudly here
instead of silently lowering a score.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from app.evaluation.metrics import Evidence, normalize

DATASET_DIR = Path(__file__).parent / "datasets"
DEFAULT_DATASET = "leave_policy"


class DatasetError(ValueError):
    pass


@dataclass(frozen=True)
class EvalQuestion:
    id: str
    question: str
    evidence: tuple[Evidence, ...]

    @property
    def answerable(self) -> bool:
        return bool(self.evidence)


@dataclass(frozen=True)
class EvalDataset:
    name: str
    description: str
    questions: tuple[EvalQuestion, ...]


def parse_dataset(raw: dict) -> EvalDataset:
    try:
        questions: list[EvalQuestion] = []
        seen: set[str] = set()
        for q in raw["questions"]:
            qid, text = str(q["id"]), str(q["question"]).strip()
            if not text:
                raise DatasetError(f"question {qid!r} is empty")
            if qid in seen:
                raise DatasetError(f"duplicate question id {qid!r}")
            seen.add(qid)
            evidence = tuple(Evidence(str(e["document"]), str(e["phrase"])) for e in q.get("evidence", []))
            if any(not normalize(e.phrase) for e in evidence):
                raise DatasetError(f"question {qid!r} has an empty evidence phrase")
            questions.append(EvalQuestion(qid, text, evidence))
        if not questions:
            raise DatasetError("the dataset has no questions")
        return EvalDataset(str(raw["name"]), str(raw.get("description", "")), tuple(questions))
    except (KeyError, TypeError) as exc:
        raise DatasetError(f"malformed dataset: {exc!r}") from exc


def load_dataset(name: str = DEFAULT_DATASET) -> EvalDataset:
    # Only bare names are accepted, so a request can never read an arbitrary file.
    if not name.isidentifier():
        raise DatasetError("unknown dataset")
    path = DATASET_DIR / f"{name}.json"
    if not path.is_file():
        raise DatasetError("unknown dataset")
    return parse_dataset(json.loads(path.read_text(encoding="utf-8")))
