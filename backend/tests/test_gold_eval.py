"""Gold-set harness: loader, matching, per-field scores and the release gate.

Runs on the tiny SYNTHETIC set in tests/fixtures/gold_synthetic with a fake
extractor, so the scoring and exit codes are tested without a provider.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.eval import gold

FIXTURE = Path(__file__).parent / "fixtures" / "gold_synthetic"

PERFECT = {
    "rx-001": [
        {"kind": "medication", "label": "Metformin 500 mg tab", "value": "1-0-1", "date": "2026-11-02"},
        {"kind": "medication", "label": "Tab Glimepiride 1 mg", "value": "1-0-0", "date": "02 Nov 2026"},
        {"kind": "allergy", "label": "Penicillin"},
    ],
    "lab-001": [
        {"kind": "observation", "label": "HbA1c", "value": "8.1", "unit": "%", "date": "2026-11-01"},
        {"kind": "observation", "label": "Fasting glucose", "value": "142", "unit": "mg/dL", "date": "2026-11-01"},
        {"kind": "observation", "label": "Haemoglobin", "value": "12.90", "unit": "gm/dl", "date": "2026-11-01"},
    ],
}


def fake(outputs):
    return lambda data, mime, doc_type, doc_id: outputs.get(doc_id, [])


def test_synthetic_set_loads_and_is_labelled_synthetic():
    manifest, root = gold.load_gold_set(FIXTURE)
    assert manifest.synthetic is True and len(manifest.documents) == 2
    assert "SYNTHETIC" in (root / "rx-001.txt").read_text()


def test_loader_refuses_missing_path_and_escaping_files(tmp_path):
    with pytest.raises(gold.GoldSetError):
        gold.load_gold_set(None)
    (tmp_path / "manifest.json").write_text(
        json.dumps({"name": "x", "documents": [{"id": "a", "file": "../etc/passwd", "mime": "text/plain"}]})
    )
    with pytest.raises(gold.GoldSetError):
        gold.load_gold_set(tmp_path)


def test_perfect_extraction_scores_one():
    manifest, root = gold.load_gold_set(FIXTURE)
    report = gold.run_gold(manifest, root, fake(PERFECT))
    out = report.as_dict()
    assert out["hallucination_rate"] == 0.0
    for f in ("label", "value", "unit", "date"):
        assert out["fields"][f]["precision"] == 1.0, f
        assert out["fields"][f]["recall"] == 1.0, f


def test_hallucinations_and_wrong_values_are_counted():
    outputs = {
        "rx-001": PERFECT["rx-001"][:2] + [{"kind": "medication", "label": "Atorvastatin 10 mg"}],
        "lab-001": [
            {"kind": "observation", "label": "HbA1c", "value": "6.1", "unit": "%", "date": "2026-11-01"},
            *PERFECT["lab-001"][1:],
        ],
    }
    manifest, root = gold.load_gold_set(FIXTURE)
    out = gold.run_gold(manifest, root, fake(outputs)).as_dict()
    assert out["hallucination_rate"] == round(1 / 6, 4)  # Atorvastatin is invented
    assert out["fields"]["label"]["recall"] == round(5 / 6, 4)  # penicillin missed
    assert out["fields"]["value"]["correct"] == 4  # HbA1c 6.1 is wrong


def test_gate_and_cli_exit_codes(tmp_path, capsys):
    loose = tmp_path / "t.toml"
    loose.write_text('[overall]\nmin_documents = 1\nmax_hallucination_rate = 0.1\n[fields.value]\nprecision = 0.9\n')
    args = ["run", "--path", str(FIXTURE), "--thresholds", str(loose)]
    assert gold.main(args, extractor=fake(PERFECT)) == 0
    assert json.loads(capsys.readouterr().out)["gate"]["passed"] is True

    bad = {"rx-001": [{"kind": "medication", "label": "Something invented"}], "lab-001": []}
    assert gold.main(args, extractor=fake(bad)) == 1
    failures = json.loads(capsys.readouterr().out)["gate"]["failures"]
    assert any("hallucination_rate" in f for f in failures)

    # The shipped release thresholds need a real-sized set.
    assert gold.main(["run", "--path", str(FIXTURE)], extractor=fake(PERFECT)) == 1
    assert "min_documents" in capsys.readouterr().out


def test_cli_refuses_stub_mode_and_missing_set(capsys, monkeypatch):
    monkeypatch.delenv("GOLD_SET_PATH", raising=False)
    assert gold.main(["run", "--path", str(FIXTURE)]) == 2  # stub mode in tests
    assert gold.main(["run"], extractor=fake(PERFECT)) == 2
