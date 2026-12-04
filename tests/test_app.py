from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from contract_auditor.schemas import ContractExtraction, LineItem

APP = str(Path(__file__).resolve().parent.parent / "app.py")


class FakeExtractor:
    """Returns the figures printed on data/sample_contract.pdf without calling a model."""

    def __init__(self, api_key: str, model: str) -> None:
        pass

    def extract(self, contract_text: str) -> ContractExtraction:
        assert "Global Logistics Partners" in contract_text
        return ContractExtraction(
            vendor_name="Global Logistics Partners LLC",
            payment_terms_days=45,
            lead_time_days=35,
            total_contract_value_usd=45_000.0,
            line_items=[
                LineItem(
                    description="Industrial Conveyor Rollers", quantity=30, unit_price_usd=500
                ),
                LineItem(description="Hydraulic Control Valves", quantity=10, unit_price_usd=3000),
            ],
        )


def test_app_asks_for_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    at = AppTest.from_file(APP, default_timeout=30).run()

    assert not at.exception
    assert "GEMINI_API_KEY is not set" in at.error[0].value


def test_sample_contract_audit_and_live_policy_change(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("contract_auditor.extraction.GeminiContractExtractor", FakeExtractor)

    at = AppTest.from_file(APP, default_timeout=30).run()
    assert at.info  # prompts for a contract before anything is selected

    at.button(key="use_sample").click().run()
    at.button(key="run_audit").click().run()

    assert not at.exception
    assert "2 policy violation" in at.error[0].value

    # Raising the limits turns the same extraction compliant, with no second model call.
    at.number_input[0].set_value(60).run()
    at.number_input[1].set_value(40).run()

    assert not at.exception
    assert not at.error
    assert "Compliant" in at.success[0].value


def test_blocked_preset_never_shows_server_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """BMW blocks scripted downloads: the page explains the manual upload, without paths."""
    from contract_auditor import presets

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(presets, "PRESET_DIR", tmp_path / "mount" / "src" / "presets")
    monkeypatch.setattr(presets, "CACHE_DIR", tmp_path / "cache")
    (tmp_path / "mount" / "src" / "presets").mkdir(parents=True)
    (tmp_path / "mount" / "src" / "presets" / "manifest.json").write_text(
        (Path(APP).parent / "data" / "public_oem_presets" / "manifest.json").read_text()
    )

    def blocked(url: str) -> bytes:
        raise TimeoutError("read timed out")

    monkeypatch.setattr(presets, "download", blocked)

    at = AppTest.from_file(APP, default_timeout=30).run()
    bmw = next(o for o in at.selectbox(key="preset").options if o.startswith("BMW IPC"))
    assert "Manual upload — publisher blocks automated downloads" in bmw
    at.selectbox(key="preset").set_value(
        next(p for p in presets.load_manifest() if p.fetch == "local")
    ).run()

    notice = at.info[0].value
    assert "bmwgroup.com blocks automated server downloads" in notice
    assert "](https://www.bmwgroup.com/" in notice  # a link to the official PDF
    assert at.button(key="scan_clauses").disabled

    # A preset that normally downloads, failing: a plain warning, no paths either.
    at.selectbox(key="preset").set_value(presets.load_manifest()[0]).run()
    at.button(key="scan_clauses").click().run()
    assert "Could not download" in at.warning[0].value

    shown = " ".join(
        str(getattr(el, "value", ""))
        for kind in ("info", "warning", "error", "markdown", "caption")
        for el in getattr(at, kind)
    )
    assert "/mount/src" not in shown
    assert str(tmp_path) not in shown
