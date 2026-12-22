"""Build app/formulary/data/nlem2022.json from two independent NLEM 2022 extractions.

The official NLEM 2022 PDF (Ministry of Health and Family Welfare; SHA-256
17dfa27760a73cee226392109a4e96f2594921431cfd6b7a8acfe8eab5e01533 as pinned
by independent projects) could not be downloaded from the build
environment, so the list is cross-checked between two independent
machine-readable extractions of it:

  primary   : an extraction that records the PDF's SHA-256 above, with
              sections and pages per medicine (385 entries).
  secondary : an extraction of the Gazette copy published by NPPA, with
              section titles (420 rows).

Every medicine of the primary extraction is kept. ``cross_checked`` is true
when the secondary extraction has the same medicine (after normalisation).
Synonyms in parentheses in either extraction ("Methylene blue") are added.

Usage::

    python scripts/build_formulary.py PRIMARY.json SECONDARY.json [OUT.json]

When the official PDF is reachable, re-run the extraction from it and
compare before trusting any entry with cross_checked=false.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "app" / "formulary" / "data" / "nlem2022.json"


def _norm(text: str) -> str:
    text = text.lower().replace("*", " ")
    text = re.sub(r"\(\s*[a-c]\s*\)", " ", text)  # "(A)" component markers
    text = re.sub(r"\s+", " ", text)
    return text.strip(" .,")


def _strip_parens(text: str) -> tuple[str, list[str]]:
    inner = [p.strip() for p in re.findall(r"\(([^()]+)\)", text)]
    base = re.sub(r"\([^()]*\)", " ", text)
    return _norm(base), [_norm(p) for p in inner if len(p.strip()) > 3]


def build(primary_path: str, secondary_path: str) -> dict:
    primary = json.loads(Path(primary_path).read_text(encoding="utf-8"))
    secondary = json.loads(Path(secondary_path).read_text(encoding="utf-8"))

    sec_by_base: dict[str, dict] = {}
    for row in secondary.get("rows", []):
        name = row.get("medicine") or ""
        if not name.strip():
            continue
        base, inner = _strip_parens(name)
        entry = sec_by_base.setdefault(base, {"synonyms": set(), "sections": set()})
        entry["synonyms"].update(inner)
        if row.get("section"):
            entry["sections"].add(str(row["section"]).split(" ", 1)[0])

    medicines = []
    for med in primary.get("medicines", []):
        name = med["name"].strip()
        base, inner = _strip_parens(name)
        key = _norm(med.get("key") or base)
        match = sec_by_base.get(base) or sec_by_base.get(key)
        synonyms = set(inner)
        sections = set(med.get("sections") or [])
        if match:
            synonyms |= match["synonyms"]
            sections |= match["sections"]
        components = [_norm(c) for c in med.get("components") or [] if c.strip()]
        medicines.append(
            {
                "name": re.sub(r"\s*\(\s*[A-C]\s*\)", "", name).strip(),
                "key": key,
                "components": components,
                "synonyms": sorted(s for s in synonyms if s and s != key),
                "sections": sorted(sections),
                "levels": med.get("levels") or [],
                "cross_checked": match is not None,
            }
        )
    medicines.sort(key=lambda m: m["key"])
    return {
        "_provenance": {
            "list": "National List of Essential Medicines 2022 (NLEM 2022), Ministry of Health and Family Welfare, Government of India, released 13 September 2022",
            "official_pdf": "https://qps.nhsrcindia.org/sites/default/files/2022-09/nlem2022.pdf (also CDSCO and NPPA)",
            "official_pdf_sha256": primary.get("pdf_sha256"),
            "primary_extraction": primary.get("source_url"),
            "secondary_extraction": secondary.get("url"),
            "method": "scripts/build_formulary.py: names, components, sections and levels of care from the primary extraction; cross_checked=true when the secondary extraction has the same medicine",
            "licence": "Government of India publication; no licence text was found on it. Only factual data (medicine names, sections, levels of care) is stored.",
            "built": "2026-12-22",
            "count": len(medicines),
            "cross_checked": sum(1 for m in medicines if m["cross_checked"]),
        },
        "medicines": medicines,
    }


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    out = Path(argv[3]) if len(argv) > 3 else OUT
    data = build(argv[1], argv[2])
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    prov = data["_provenance"]
    print(f"wrote {out}: {prov['count']} medicines, {prov['cross_checked']} cross-checked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
