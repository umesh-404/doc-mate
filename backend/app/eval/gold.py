"""Gold-set evaluation of extraction, and the release gate.

The gold set is de-identified real documents with human-annotated expected
items. It holds patient-derived data, so it lives OUTSIDE git: point
``GOLD_SET_PATH`` (or ``--path``) at a directory holding ``manifest.json``
and the files it names::

    {
      "name": "pilot-hospital-2027-01",
      "synthetic": false,
      "documents": [
        {"id": "rx-0001", "file": "rx-0001.jpg", "mime": "image/jpeg",
         "doc_type": "prescription",
         "items": [{"kind": "medication", "label": "Metformin 500 mg",
                    "value": "1-0-1", "unit": null, "date": null}]}
      ]
    }

Scoring, per document then summed over the set:

* Predicted items are matched one-to-one to expected items of the same kind
  by label (normalised; rapidfuzz token-sort >= ``LABEL_MATCH``, or the same
  formulary generic for medicines).
* ``label`` precision = matched / predicted, recall = matched / expected.
* ``value``, ``unit``, ``date``: a predicted field is correct only on a
  matched item whose expected field is equal after normalisation (numbers
  compared as numbers, units through the unit normaliser, dates as ISO
  dates). Precision = correct / predicted items carrying the field; recall =
  correct / expected items carrying it.
* hallucination rate = predicted items matching no expected item / predicted.

``python -m app.eval.gold run`` exits 0 when every threshold in the
thresholds file (default ``app/eval/gold_thresholds.toml``) is met, 1 when
any is missed, and 2 on a configuration error (no gold set, stub mode).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field
from rapidfuzz import fuzz

FIELDS = ("label", "value", "unit", "date")
LABEL_MATCH = 85.0
DEFAULT_THRESHOLDS = Path(__file__).resolve().parent / "gold_thresholds.toml"


# ---------------------------------------------------------------------------
# Schema and loader
# ---------------------------------------------------------------------------
class GoldItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["observation", "medication", "allergy", "condition", "procedure"]
    label: str = Field(min_length=1)
    value: str | None = None
    unit: str | None = None
    date: str | None = None


class GoldDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    file: str = Field(min_length=1)
    mime: str
    doc_type: str = "other"
    items: list[GoldItem] = Field(default_factory=list)


class GoldManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    synthetic: bool = False
    version: str = "1"
    documents: list[GoldDocument] = Field(min_length=1)


class GoldSetError(RuntimeError):
    pass


def load_gold_set(path: str | os.PathLike | None) -> tuple[GoldManifest, Path]:
    if not path:
        raise GoldSetError("no gold set: set GOLD_SET_PATH or pass --path")
    root = Path(path)
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise GoldSetError(f"no manifest.json in {root}")
    manifest = GoldManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    for doc in manifest.documents:
        target = (root / doc.file).resolve()
        if root.resolve() not in target.parents or not target.is_file():
            raise GoldSetError(f"document {doc.id}: file missing or outside the gold set")
    return manifest, root


# ---------------------------------------------------------------------------
# Normalisation and matching
# ---------------------------------------------------------------------------
def _norm_label(text: str | None) -> str:
    return " ".join(str(text or "").lower().replace(".", " ").split())


def _norm_value(value: str | None):
    from app.ingestion.postprocess import parse_value_num

    if value is None or not str(value).strip():
        return None
    num = parse_value_num(str(value))
    return num if num is not None else " ".join(str(value).lower().split())


def _norm_unit(unit: str | None):
    from app.ingestion.postprocess import normalise_unit

    out = normalise_unit(unit)
    return out.lower() if out else None


# Day-first, as Indian reports print dates.
_DATE_FORMATS = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d-%b-%Y", "%d %B %Y", "%d/%m/%y", "%d-%b-%y")


def _norm_date(text: str | None):
    if not text:
        return None
    raw = " ".join(str(text).strip().split())
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return raw.lower()


_NORMALISERS = {"value": _norm_value, "unit": _norm_unit, "date": _norm_date}


def _same_item(pred: dict, gold: GoldItem) -> float:
    if pred.get("kind") != gold.kind:
        return 0.0
    score = fuzz.token_sort_ratio(_norm_label(pred.get("label")), _norm_label(gold.label))
    if gold.kind == "medication" and score < LABEL_MATCH:
        from app.formulary import match_drug

        a, b = match_drug(str(pred.get("label") or "")), match_drug(gold.label)
        if a.matched and b.matched and a.name == b.name:
            score = max(score, LABEL_MATCH)
    return score


def match_items(pred: list[dict], gold: list[GoldItem]) -> list[tuple[int, int]]:
    """Greedy one-to-one matching, best label score first."""
    pairs = []
    for i, p in enumerate(pred):
        for j, g in enumerate(gold):
            s = _same_item(p, g)
            if s >= LABEL_MATCH:
                pairs.append((s, i, j))
    pairs.sort(reverse=True)
    used_p: set[int] = set()
    used_g: set[int] = set()
    out = []
    for _, i, j in pairs:
        if i in used_p or j in used_g:
            continue
        used_p.add(i)
        used_g.add(j)
        out.append((i, j))
    return out


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------
@dataclass
class FieldCounts:
    correct: int = 0
    predicted: int = 0
    expected: int = 0

    def precision(self) -> float | None:
        return None if self.predicted == 0 else round(self.correct / self.predicted, 4)

    def recall(self) -> float | None:
        return None if self.expected == 0 else round(self.correct / self.expected, 4)


@dataclass
class GoldReport:
    name: str
    synthetic: bool
    documents: int = 0
    predicted_items: int = 0
    expected_items: int = 0
    unmatched_predicted: int = 0
    fields: dict[str, FieldCounts] = field(default_factory=lambda: {f: FieldCounts() for f in FIELDS})
    per_document: list[dict] = field(default_factory=list)

    def hallucination_rate(self) -> float | None:
        if self.predicted_items == 0:
            return None
        return round(self.unmatched_predicted / self.predicted_items, 4)

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "synthetic": self.synthetic,
            "documents": self.documents,
            "predicted_items": self.predicted_items,
            "expected_items": self.expected_items,
            "hallucination_rate": self.hallucination_rate(),
            "fields": {
                f: {"precision": c.precision(), "recall": c.recall(), "correct": c.correct,
                    "predicted": c.predicted, "expected": c.expected}
                for f, c in self.fields.items()
            },
            "per_document": self.per_document,
        }


def score_document(report: GoldReport, doc_id: str, pred: list[dict], gold: list[GoldItem]) -> None:
    pairs = match_items(pred, gold)
    matched_p = {i for i, _ in pairs}
    report.documents += 1
    report.predicted_items += len(pred)
    report.expected_items += len(gold)
    report.unmatched_predicted += len(pred) - len(matched_p)
    lab = report.fields["label"]
    lab.correct += len(pairs)
    lab.predicted += len(pred)
    lab.expected += len(gold)
    by_pred = dict(pairs)
    for fname, norm in _NORMALISERS.items():
        counts = report.fields[fname]
        counts.expected += sum(1 for g in gold if getattr(g, fname))
        for i, p in enumerate(pred):
            if p.get(fname) in (None, ""):
                continue
            counts.predicted += 1
            j = by_pred.get(i)
            if j is None:
                continue
            expected = getattr(gold[j], fname)
            if expected and norm(p.get(fname)) == norm(expected):
                counts.correct += 1
    report.per_document.append(
        {"id": doc_id, "predicted": len(pred), "expected": len(gold), "matched": len(pairs)}
    )


Extractor = Callable[[bytes, str, str, str], list[dict]]


def default_extractor(file_bytes: bytes, mime: str, doc_type: str, doc_id: str) -> list[dict]:
    from app.ingestion.postprocess import shape_items
    from app.llm import service as llm

    result = llm.extract_document(file_bytes, mime, doc_type, seed=doc_id, document_id=f"gold:{doc_id}")
    return shape_items(result.get("items") or [], model=result.get("model") or "unknown")


def run_gold(manifest: GoldManifest, root: Path, extractor: Extractor = default_extractor) -> GoldReport:
    report = GoldReport(name=manifest.name, synthetic=manifest.synthetic)
    for doc in manifest.documents:
        data = (root / doc.file).read_bytes()
        pred = extractor(data, doc.mime, doc.doc_type, doc.id)
        score_document(report, doc.id, pred, doc.items)
    return report


# ---------------------------------------------------------------------------
# Release gate
# ---------------------------------------------------------------------------
def load_thresholds(path: str | os.PathLike | None) -> dict:
    with open(path or DEFAULT_THRESHOLDS, "rb") as fh:
        return tomllib.load(fh)


def gate(report: GoldReport, thresholds: dict) -> list[str]:
    """Every threshold the report misses (empty list = pass)."""
    failures: list[str] = []
    overall = thresholds.get("overall", {})
    if report.documents < int(overall.get("min_documents", 1)):
        failures.append(f"documents {report.documents} < min_documents {overall.get('min_documents', 1)}")
    max_h = overall.get("max_hallucination_rate")
    rate = report.hallucination_rate()
    if max_h is not None and rate is not None and rate > float(max_h):
        failures.append(f"hallucination_rate {rate} > {max_h}")
    for fname, limits in (thresholds.get("fields") or {}).items():
        counts = report.fields.get(fname)
        if counts is None:
            failures.append(f"unknown field '{fname}' in thresholds")
            continue
        for metric in ("precision", "recall"):
            minimum = limits.get(metric)
            if minimum is None:
                continue
            got = getattr(counts, metric)()
            if got is None:
                if counts.expected or counts.predicted:
                    failures.append(f"{fname}.{metric} undefined")
                continue
            if got < float(minimum):
                failures.append(f"{fname}.{metric} {got} < {minimum}")
    return failures


def main(argv: list[str] | None = None, extractor: Extractor | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.eval.gold")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="score extraction on the gold set and apply the release gate")
    run.add_argument("--path", default=os.environ.get("GOLD_SET_PATH"))
    run.add_argument("--thresholds", default=os.environ.get("GOLD_THRESHOLDS_PATH"))
    run.add_argument("--json", action="store_true", help="print the full report as JSON")
    run.add_argument(
        "--allow-stub", action="store_true", help="run even in stub mode (scores are meaningless)"
    )
    args = parser.parse_args(argv)

    if extractor is None:
        from app.llm import service as llm

        if llm.is_stub_mode() and not args.allow_stub:
            print("refusing to score the gold set in stub mode (configure a real provider)", file=sys.stderr)
            return 2
        extractor = default_extractor
    try:
        manifest, root = load_gold_set(args.path)
        thresholds = load_thresholds(args.thresholds)
    except (GoldSetError, OSError, ValueError) as exc:
        print(f"gold set error: {exc}", file=sys.stderr)
        return 2
    report = run_gold(manifest, root, extractor)
    failures = gate(report, thresholds)
    summary = report.as_dict()
    if not args.json:
        summary.pop("per_document", None)
    summary["gate"] = {"passed": not failures, "failures": failures}
    print(json.dumps(summary, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
