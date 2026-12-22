"""Faithfulness check per summary line, and the completeness gate.

Faithfulness
------------
Every non-``flags`` line is checked against the text of the sources it cites
(the structured facts and narrative prose of those documents):

* the deterministic lexical + numeric check (:mod:`app.safety.grounding`)
  always runs: a number in the line that is absent from its cited source
  fails the line, whatever else says;
* in real mode (``FAITHFULNESS_MODE=auto`` or ``llm``) an LLM judge on Vertex
  (``LLM_MODEL_JUDGE``, default gemini-3.5-flash-lite) also decides, per line,
  whether the cited source entails it. A line passes only if the judge says
  ``entailed`` and the numeric check passes. If the judge call fails, the
  lexical result stands and the method records that the judge was
  unavailable.

A self-hosted NLI cross-encoder was considered and not used: it would add
PyTorch and a model download to the API image, and the candidate models'
cards and licences could not be checked from the build environment.

Lines that fail are dropped (``FAITHFULNESS_ACTION=drop``, default) or kept
with ``grounded=false`` and a note (``flag``). The grounding score is the
fraction of graded lines that passed, recorded before any line is dropped.

Completeness gate
-----------------
Every verified allergy and every verified high-alert medication
(``data.formulary.high_alert``) must appear in a non-flags line. If any is
missing the summary is marked incomplete: the gate result is stored in
``generation_metadata["completeness"]`` and a high-severity flag naming the
missing items (verified facts, with citations) is added at the top of
``flags``.
"""

from __future__ import annotations

import logging
import re

from rapidfuzz import fuzz

from app.core.config import settings
from app.safety.grounding import GROUNDING_METHOD, assess_item

logger = logging.getLogger("docmate.safety")

_SOURCE_MAX_CHARS = 4000
MENTION_THRESHOLD = 90.0


def _fact_line(fact: dict) -> str:
    parts = [str(fact.get(k) or "") for k in ("label", "value", "unit")]
    if fact.get("date"):
        parts.append(f"({fact['date']})")
    return " ".join(p for p in parts if p).strip()


def _sources_by_doc(context: list[dict]) -> dict[str, str]:
    out: dict[str, list[str]] = {}
    for fact in context or []:
        out.setdefault(str(fact.get("document_id")), []).append(_fact_line(fact))
    return {k: "\n".join(v) for k, v in out.items()}


def _mode() -> str:
    mode = (settings.faithfulness_mode or "auto").strip().lower()
    if mode == "auto":
        from app.llm import service as llm  # noqa: PLC0415

        return "lexical" if llm.is_stub_mode() else "llm"
    return mode if mode in ("llm", "lexical") else "lexical"


def check_faithfulness(
    sections: list[dict], context: list[dict], *, summary_ref: str | None = None
) -> tuple[list[dict], dict]:
    sources = _sources_by_doc(context)
    graded: list[tuple[int, int, dict, str]] = []  # (section idx, item idx, item, source)
    out_sections: list[dict] = []
    for s_idx, section in enumerate(sections):
        items = [dict(it) for it in section.get("items", [])]
        out_sections.append({**section, "items": items})
        if section.get("key") == "flags":
            continue
        for i_idx, item in enumerate(items):
            source = "\n".join(
                sources.get(str(c.get("document_id")), "") for c in item.get("citations") or []
            ).strip()
            graded.append((s_idx, i_idx, item, source))

    # 1. Deterministic check on every line.
    for _, _, item, source in graded:
        ok, note = assess_item(item, source)
        item["grounded"], item["grounding_note"] = ok, (None if ok else note)
        item["_numbers_ok"] = not (note or "").startswith("Value(s) not found")

    method = GROUNDING_METHOD
    mode = _mode()
    judge_model = None
    if mode == "llm" and graded:
        from app.llm import models  # noqa: PLC0415
        from app.llm import service as llm  # noqa: PLC0415

        pairs = [
            {"id": n, "claim": item.get("text", ""), "source": source[:_SOURCE_MAX_CHARS]}
            for n, (_, _, item, source) in enumerate(graded)
        ]
        try:
            verdicts = llm.judge_lines(pairs, summary_ref=summary_ref)
            judge_model = models.judge_model(settings)
            method = f"llm-judge ({judge_model}) + numeric"
            for n, (_, _, item, _) in enumerate(graded):
                verdict = (verdicts.get(n) or {}).get("verdict")
                ok = verdict == "entailed" and item["_numbers_ok"]
                item["grounded"] = ok
                if not ok:
                    if verdict == "entailed":
                        item["grounding_note"] = item.get("grounding_note")
                    else:
                        item["grounding_note"] = {
                            "not_entailed": "Not supported by the cited source.",
                            "unclear": "The cited source does not clearly support this line.",
                        }.get(verdict or "", "The faithfulness check returned no verdict for this line.")
                else:
                    item["grounding_note"] = None
        except Exception as exc:  # noqa: BLE001 - fall back to the lexical result
            method = f"{GROUNDING_METHOD} (judge unavailable: {type(exc).__name__})"
            logger.warning("faithfulness judge failed (%s); lexical result kept", type(exc).__name__)

    passed = sum(1 for _, _, item, _ in graded if item["grounded"])
    score = 1.0 if not graded else round(passed / len(graded), 4)
    action = (settings.faithfulness_action or "drop").strip().lower()
    dropped = 0
    for _, _, item, _ in graded:
        item.pop("_numbers_ok", None)
    if action == "drop":
        for section in out_sections:
            if section.get("key") == "flags":
                continue
            keep = [it for it in section["items"] if it.get("grounded", True)]
            dropped += len(section["items"]) - len(keep)
            section["items"] = keep
    grounding = {
        "score": score,
        "method": method,
        "unsupported_count": len(graded) - passed,
        "dropped_count": dropped,
        "action": "drop" if action == "drop" else "flag",
    }
    if judge_model:
        grounding["judge_model"] = judge_model
    return out_sections, grounding


# ---------------------------------------------------------------------------
# Completeness gate
# ---------------------------------------------------------------------------
def _name_variants(fact: dict) -> list[str]:
    names = [str(fact.get("label") or "")]
    if fact.get("formulary_name"):
        names.append(str(fact["formulary_name"]))
    if fact.get("kind") == "medication":
        from app.formulary.normalise import clean_drug_name  # noqa: PLC0415

        names.append(clean_drug_name(str(fact.get("label") or "")))
    return [re.sub(r"\s+", " ", n.lower()).strip() for n in names if n and n.strip()]


def _mentioned(fact: dict, texts: list[str]) -> bool:
    for name in _name_variants(fact):
        for text in texts:
            if len(name) >= 3 and fuzz.partial_ratio(name, text) >= MENTION_THRESHOLD:
                return True
    return False


def completeness_gate(sections: list[dict], verified_facts: list[dict]) -> dict:
    """Which verified allergies / high-alert medicines the summary misses."""
    texts = [
        str(item.get("text") or "").lower()
        for section in sections
        if section.get("key") != "flags"
        for item in section.get("items", [])
    ]
    required = [
        f
        for f in verified_facts
        if f.get("kind") == "allergy" or (f.get("kind") == "medication" and f.get("high_alert"))
    ]
    missing = [f for f in required if not _mentioned(f, texts)]
    return {
        "complete": not missing,
        "required_count": len(required),
        "missing": [
            {
                "kind": f.get("kind"),
                "label": f.get("label"),
                "item_id": f.get("item_id"),
                "document_id": f.get("document_id"),
            }
            for f in missing
        ],
    }


def incomplete_flag(gate: dict, facts: list[dict]) -> dict | None:
    if gate["complete"]:
        return None
    by_id = {f.get("item_id"): f for f in facts}
    names = []
    cites = []
    for miss in gate["missing"]:
        fact = by_id.get(miss.get("item_id")) or {}
        kind = "allergy" if miss["kind"] == "allergy" else "high-alert medicine"
        names.append(f"{miss['label']} ({kind})")
        if miss.get("document_id"):
            cites.append({"document_id": miss["document_id"], "label": fact.get("citation_label") or "Source"})
    return {
        "text": "Summary incomplete: verified "
        + "; ".join(names)
        + " not covered above. Check the record before prescribing.",
        "severity": "high",
        "verified": True,
        "citations": cites[:5],
    }
