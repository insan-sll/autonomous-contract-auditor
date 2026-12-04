from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from contract_auditor import presets
from contract_auditor.presets import Preset, PresetError, get_preset, load_manifest, load_preset

PDF = b"%PDF-1.7 test body"


def _manifest(tmp: Path, fetch: str = "download") -> Preset:
    entry = {
        "id": "acme",
        "title": "Acme terms",
        "issuer": "Acme GmbH",
        "jurisdiction": "Germany",
        "language": "en",
        "url": "https://example.com/acme.pdf",
        "filename": "acme.pdf",
        "pages": 1,
        "fetch": fetch,
        "sha256": hashlib.sha256(PDF).hexdigest(),
    }
    (tmp / "manifest.json").write_text(json.dumps({"presets": [entry]}))
    return get_preset("acme", tmp)


def test_bundled_manifest_lists_the_public_presets() -> None:
    items = {p.id: p for p in load_manifest()}

    assert {"bosch-germany", "siemens-gpc", "mercedes-aeb", "zeiss-terms", "bmw-ipc"} <= set(items)
    assert items["siemens-gpc"].jurisdiction == "Spain"
    assert items["zeiss-terms"].jurisdiction == "United States"
    assert items["bmw-ipc"].fetch == "local"
    assert all(len(p.sha256) == 64 and p.url.startswith("https://") for p in items.values())


def test_local_copy_wins_and_is_verified(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    preset = _manifest(tmp_path)
    (tmp_path / "acme.pdf").write_bytes(PDF)
    monkeypatch.setattr(presets, "download", lambda url: pytest.fail("must not download"))

    doc = load_preset(preset, tmp_path, tmp_path / "cache")

    assert doc.origin == "local copy"
    assert doc.matches_manifest


def test_download_is_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    preset = _manifest(tmp_path)
    calls: list[str] = []

    def fake_download(url: str) -> bytes:
        calls.append(url)
        return PDF

    monkeypatch.setattr(presets, "download", fake_download)
    first = load_preset(preset, tmp_path, tmp_path / "cache")
    second = load_preset(preset, tmp_path, tmp_path / "cache")

    assert (first.origin, second.origin) == ("publisher's site", "download cache")
    assert calls == ["https://example.com/acme.pdf"]


def test_changed_pdf_is_flagged_not_hidden(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    preset = _manifest(tmp_path)
    monkeypatch.setattr(presets, "download", lambda url: b"%PDF-1.7 a newer version")

    assert not load_preset(preset, tmp_path, tmp_path / "cache").matches_manifest


def test_blocked_site_explains_the_drop_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    preset = _manifest(tmp_path, fetch="local")

    def blocked(url: str) -> bytes:
        raise TimeoutError("read timed out")

    monkeypatch.setattr(presets, "download", blocked)
    with pytest.raises(PresetError, match="Save the PDF"):
        load_preset(preset, tmp_path, tmp_path / "cache")


def test_non_pdf_response_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    preset = _manifest(tmp_path)
    monkeypatch.setattr(presets, "download", lambda url: b"<html>blocked</html>")

    with pytest.raises(PresetError, match="did not return a PDF"):
        load_preset(preset, tmp_path, tmp_path / "cache")
