"""Map an extracted medication label to a generic name in the formulary.

Sources (provenance headers in ``app/formulary/data/``):

* ``nlem2022.json``: India's National List of Essential Medicines 2022.
* ``high_alert_rules.json``: high-alert categories from the ISMP acute-care
  list (2024).
* ``synonyms.json``: INN / USAN name pairs.
* ``FORMULARY_ALIASES_PATH`` (optional, hospital-supplied JSON
  ``{"aliases": {"<brand or local name>": "<generic in the formulary>"}}``):
  the hospital pharmacy's brand-to-generic map. No brand map ships in the
  repository because no public, licence-clear Indian brand list was found;
  an alias whose target is not in the formulary is ignored.

Rules (PROJECT.md section 4: never guess):

* Dosage-form words and strengths are stripped ("Tab. Metformin 500 mg" ->
  "metformin"); combinations split on "+".
* Exact match on name, component, synonym or alias first; then a fuzzy match
  with rapidfuzz (token-sort ratio) at or above ``FUZZY_THRESHOLD``. A fuzzy
  match whose runner-up is within ``AMBIGUITY_MARGIN`` is treated as no
  match, with both candidates listed: an ambiguous name is never resolved.
* An unknown name returns ``matched=False``; the caller flags the item for
  review. The extracted label is never replaced.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz, process

_DATA = Path(__file__).resolve().parent / "data"
SOURCE = "NLEM 2022"
FUZZY_THRESHOLD = 85.0
AMBIGUITY_MARGIN = 5.0

_FORM_WORDS = (
    r"tab|tabs|tablet|tablets|cap|caps|capsule|capsules|inj|injection|syp|syr|syrup|"
    r"susp|suspension|oint|ointment|cream|gel|drops|drop|eye|ear|nasal|spray|inhaler|"
    r"rotacap|rotacaps|respule|respules|sachet|powder|lotion|solution|soln|oral|liquid|"
    r"iv|im|sc|sr|er|xr|cr|mr|od|ds|forte|plus|t\.|tab\.|cap\.|inj\."
)
_FORM_RE = re.compile(rf"(?<![a-z])(?:{_FORM_WORDS})(?![a-z])\.?", re.IGNORECASE)
_STRENGTH_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:mg|mcg|µg|ug|g|gm|ml|iu|units?|%|mmol|meq)(?:\s*/\s*\d*\s*(?:ml|g|dose))?",
    re.IGNORECASE,
)


@dataclass
class FormularyMatch:
    matched: bool
    name: str | None = None
    high_alert: bool = False
    high_alert_categories: list[str] = field(default_factory=list)
    method: str | None = None  # exact | synonym | alias | fuzzy
    score: float | None = None
    query: str = ""
    candidates: list[str] = field(default_factory=list)
    components: list[str] = field(default_factory=list)

    def as_data(self) -> dict:
        """The ``ClinicalItem.data["formulary"]`` contract shape (plus detail)."""
        out = {
            "matched": self.matched,
            "name": self.name,
            "high_alert": self.high_alert,
            "source": SOURCE,
        }
        if self.method:
            out["method"] = self.method
        if self.score is not None:
            out["score"] = round(self.score, 1)
        if self.high_alert_categories:
            out["high_alert_categories"] = self.high_alert_categories
        if self.candidates:
            out["candidates"] = self.candidates[:3]
        if len(self.components) > 1:
            out["components"] = self.components
        return out


def clean_drug_name(label: str) -> str:
    text = (label or "").lower()
    text = _STRENGTH_RE.sub(" ", text)
    text = _FORM_RE.sub(" ", text)
    text = re.sub(r"\d+(?:[-/]\d+)+", " ", text)  # dosing patterns like 1-0-1
    text = re.sub(r"(?<![a-z0-9-])\d+(?:\.\d+)?(?![a-z0-9-])", " ", text)  # bare strengths
    text = re.sub(r"[^a-z0-9+\- ]", " ", text)
    return re.sub(r"\s+", " ", text).strip(" -")


@dataclass
class _Index:
    by_key: dict[str, dict]  # lookup string -> medicine
    methods: dict[str, str]  # lookup string -> exact|synonym|alias
    keys: list[str]


def _high_alert_for(med: dict, rules: list[dict]) -> list[str]:
    cats: list[str] = []
    names = {med["key"], *med.get("components", []), *med.get("synonyms", [])}
    for rule in rules:
        hit = any(n in names for n in rule.get("names", []))
        hit = hit or any(n.startswith(p) for p in rule.get("name_prefixes", []) for n in names)
        sections = med.get("sections", [])
        hit = hit or any(
            s == sec or s.startswith(sec + ".") for sec in rule.get("nlem_sections", []) for s in sections
        )
        if hit:
            cats.append(rule["id"])
    return cats


@lru_cache(maxsize=1)
def _load() -> _Index:
    nlem = json.loads((_DATA / "nlem2022.json").read_text(encoding="utf-8"))
    rules = json.loads((_DATA / "high_alert_rules.json").read_text(encoding="utf-8"))["categories"]
    synonyms = json.loads((_DATA / "synonyms.json").read_text(encoding="utf-8"))["synonyms"]

    by_key: dict[str, dict] = {}
    methods: dict[str, str] = {}
    for med in nlem["medicines"]:
        med = dict(med)
        med["high_alert_categories"] = _high_alert_for(med, rules)
        by_key[med["key"]] = med
        methods[med["key"]] = "exact"
    # Single-ingredient medicines are also found by their component name.
    for med in list(by_key.values()):
        if len(med["components"]) == 1 and med["components"][0] not in by_key:
            by_key[med["components"][0]] = med
            methods[med["components"][0]] = "exact"
        for syn in med.get("synonyms", []):
            if syn not in by_key:
                by_key[syn] = med
                methods[syn] = "synonym"
    for alt, target in synonyms.items():
        if target in by_key and alt not in by_key:
            by_key[alt] = by_key[target]
            methods[alt] = "synonym"
    alias_path = os.environ.get("FORMULARY_ALIASES_PATH")
    if alias_path and Path(alias_path).is_file():
        aliases = json.loads(Path(alias_path).read_text(encoding="utf-8")).get("aliases", {})
        for alias, target in aliases.items():
            alias_key, target_key = clean_drug_name(alias), clean_drug_name(target)
            if target_key in by_key and alias_key:
                by_key[alias_key] = by_key[target_key]
                methods[alias_key] = "alias"
    return _Index(by_key=by_key, methods=methods, keys=list(by_key))


def reset_cache() -> None:
    _load.cache_clear()
    match_drug.cache_clear()


def _match_one(query: str) -> FormularyMatch:
    index = _load()
    if not query:
        return FormularyMatch(matched=False, query=query)
    med = index.by_key.get(query)
    if med is not None:
        return _result(med, query, index.methods[query], 100.0)
    # Alias / brand keys may include strength words that were stripped: try
    # each whole word too ("dolo" from "dolo 650").
    results = process.extract(query, index.keys, scorer=fuzz.token_sort_ratio, limit=5)
    if not results:
        return FormularyMatch(matched=False, query=query)
    best_key, best_score, _ = results[0]
    distinct = [(k, s) for k, s, _ in results if index.by_key[k]["key"] != index.by_key[best_key]["key"]]
    if best_score < FUZZY_THRESHOLD:
        return FormularyMatch(
            matched=False, query=query, candidates=[index.by_key[k]["name"] for k, s, _ in results[:3] if s >= 70]
        )
    if distinct and best_score - distinct[0][1] < AMBIGUITY_MARGIN:
        return FormularyMatch(
            matched=False,
            query=query,
            method="ambiguous",
            candidates=[index.by_key[best_key]["name"], index.by_key[distinct[0][0]]["name"]],
        )
    return _result(index.by_key[best_key], query, "fuzzy", float(best_score))


def _result(med: dict, query: str, method: str, score: float) -> FormularyMatch:
    cats = med.get("high_alert_categories", [])
    return FormularyMatch(
        matched=True,
        name=med["name"],
        high_alert=bool(cats),
        high_alert_categories=list(cats),
        method=method,
        score=score if method == "fuzzy" else None,
        query=query,
        components=list(med.get("components", [])),
    )


@lru_cache(maxsize=4096)
def match_drug(label: str) -> FormularyMatch:
    """Normalise a medication label. Combinations match only if every part does."""
    query = clean_drug_name(label)
    whole = _match_one(query)
    if whole.matched or "+" not in query:
        return whole
    parts = [p.strip() for p in query.split("+") if p.strip()]
    matches = [_match_one(p) for p in parts]
    if not matches or not all(m.matched for m in matches):
        return FormularyMatch(matched=False, query=query, candidates=[m.name for m in matches if m.name])
    cats = sorted({c for m in matches for c in m.high_alert_categories})
    return FormularyMatch(
        matched=True,
        name=" + ".join(m.name for m in matches if m.name),
        high_alert=bool(cats),
        high_alert_categories=cats,
        method="components",
        query=query,
        components=[m.name for m in matches if m.name],
    )
