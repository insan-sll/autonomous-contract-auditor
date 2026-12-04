from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient

from contract_auditor import presets
from contract_auditor.api import app, get_settings
from contract_auditor.config import Settings
from contract_auditor.presets import Preset, PresetDocument, PresetError

MakePdf = Callable[[str | None], bytes]
TERMS = (
    "7. Payment Terms\nUnless otherwise agreed, the invoice shall be paid within 60 days after "
    "receipt of a duly issued invoice."
)


@pytest.fixture
def client() -> Iterator[TestClient]:
    # No API key: the clause scan must work without one.
    app.dependency_overrides[get_settings] = lambda: Settings(gemini_api_key=None)
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_scan_upload_needs_no_api_key(client: TestClient, make_pdf: MakePdf) -> None:
    pdf = make_pdf(TERMS)
    response = client.post("/scan-clauses", files={"file": ("terms.pdf", pdf, "application/pdf")})

    assert response.status_code == 200
    body = response.json()
    assert body["scan"]["payment_days"]["value"] == 60
    assert body["scan"]["payment_days"]["citation"]["page"] == 1
    assert body["checks"][0] == {
        "field": "payment_days",
        "status": "deviation",
        "detail": "Net 60 vs policy Net 30",
    }


def test_scan_upload_policy_from_query(client: TestClient, make_pdf: MakePdf) -> None:
    pdf = make_pdf(TERMS)
    response = client.post(
        "/scan-clauses?max_payment_days=60",
        files={"file": ("terms.pdf", pdf, "application/pdf")},
    )
    assert response.json()["checks"][0]["status"] == "ok"


def test_scan_upload_rejects_non_pdf(client: TestClient) -> None:
    response = client.post("/scan-clauses", files={"file": ("a.txt", b"hello", "text/plain")})
    assert response.status_code == 415


def test_presets_are_listed(client: TestClient) -> None:
    ids = [p["id"] for p in client.get("/presets").json()]
    assert "bosch-germany" in ids


def test_preset_scan(
    client: TestClient, make_pdf: MakePdf, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = make_pdf(TERMS)

    def fake_load(preset: Preset) -> PresetDocument:
        return PresetDocument(preset, pdf, "download")

    monkeypatch.setattr("contract_auditor.api.load_preset", fake_load)
    response = client.get("/presets/bosch-germany/scan")

    assert response.status_code == 200
    assert response.json()["source"].startswith("Bosch")


def test_unknown_preset_is_404(client: TestClient) -> None:
    assert client.get("/presets/nope/scan").status_code == 404


def test_blocked_preset_is_502(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def blocked(preset: Preset) -> PresetDocument:
        raise PresetError("Could not download.")

    monkeypatch.setattr("contract_auditor.api.load_preset", blocked)
    assert client.get("/presets/bmw-ipc/scan").status_code == 502
    assert presets.DISCLAIMER  # shown by the app beside every preset
