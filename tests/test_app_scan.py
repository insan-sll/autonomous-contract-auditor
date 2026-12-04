from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from streamlit.testing.v1 import AppTest

from contract_auditor.presets import Preset, PresetDocument

APP = str(Path(__file__).resolve().parent.parent / "app.py")


def _terms_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(
        pymupdf.Rect(50, 50, 550, 700),
        "6 Pricing\nUnless otherwise agreed, the prices are Free Carrier (FCA Incoterms 2020).\n"
        "7 Payment Terms\nThe invoice shall be paid within 30 days after receipt.\n"
        "9.6 The limitation period for claims for defects shall be three years.",
        fontsize=11,
    )
    data: bytes = doc.tobytes()
    doc.close()
    return data


def test_preset_scan_runs_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def fake_load(preset: Preset) -> PresetDocument:
        return PresetDocument(preset, _terms_pdf(), "download")

    monkeypatch.setattr("contract_auditor.presets.load_preset", fake_load)
    at = AppTest.from_file(APP, default_timeout=30).run()

    assert at.selectbox(key="preset").value.id == "bosch-germany"  # a real preset by default
    assert "zero proprietary data" in at.caption[0].value

    at.button(key="scan_clauses").click().run()

    assert not at.exception
    assert any("1 deviation(s)" in m.value for m in at.markdown)
    table = at.dataframe[0].value
    assert list(table["Found"][:3]) == ["30 days", "not stated", "36 months"]
    # The LLM section below still asks for its key.
    assert "GEMINI_API_KEY is not set" in at.error[0].value
