"""Publicly published OEM purchasing terms, loaded on demand for the rule-based scanner.

The PDFs are not stored in the repo. Each one is read from, in order:
1. a copy dropped into data/public_oem_presets/ (needed for BMW, whose site blocks scripts),
2. a download cache in the system temp folder,
3. the publisher's URL, fetched once.
Every copy is checked against the SHA-256 in data/public_oem_presets/manifest.json. A
publisher can update a PDF in place; the result then says so instead of failing.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

PRESET_DIR = Path(__file__).resolve().parents[2] / "data" / "public_oem_presets"
CACHE_DIR = Path(tempfile.gettempdir()) / "contract_auditor_presets"
_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
DISCLAIMER = (
    "Publicly published OEM purchasing terms for technical demonstration only — "
    "zero proprietary data."
)


class PresetError(RuntimeError):
    """The preset PDF could not be found or downloaded."""


class Preset(BaseModel):
    id: str
    title: str
    issuer: str
    jurisdiction: str
    language: str
    url: str
    filename: str
    pages: int
    fetch: str  # "download", or "local" when the publisher blocks scripted requests
    sha256: str


@dataclass(frozen=True)
class PresetDocument:
    preset: Preset
    pdf_bytes: bytes
    origin: str  # "local copy", "download cache" or "publisher's site"

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.pdf_bytes).hexdigest()

    @property
    def matches_manifest(self) -> bool:
        return self.sha256 == self.preset.sha256


def load_manifest(preset_dir: Path = PRESET_DIR) -> list[Preset]:
    data = json.loads((preset_dir / "manifest.json").read_text(encoding="utf-8"))
    return [Preset.model_validate(p) for p in data["presets"]]


def get_preset(preset_id: str, preset_dir: Path = PRESET_DIR) -> Preset:
    for p in load_manifest(preset_dir):
        if p.id == preset_id:
            return p
    raise KeyError(preset_id)


def download(url: str, timeout: float = 30.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(
        request, timeout=timeout
    ) as response:  # only manifest URLs reach here
        body: bytes = response.read()
    return body


def load_preset(
    preset: Preset, preset_dir: Path = PRESET_DIR, cache_dir: Path = CACHE_DIR
) -> PresetDocument:
    local = preset_dir / preset.filename
    if local.is_file():
        return PresetDocument(preset, local.read_bytes(), "local copy")
    cached = cache_dir / preset.filename
    if cached.is_file():
        return PresetDocument(preset, cached.read_bytes(), "download cache")
    try:
        body = download(preset.url)
    except Exception as exc:
        hint = (
            f" Save the PDF from {preset.url} as {local} and run again."
            if preset.fetch == "local"
            else ""
        )
        raise PresetError(f"Could not download {preset.title}.{hint}") from exc
    if not body.startswith(b"%PDF-"):
        raise PresetError(f"{preset.url} did not return a PDF.")
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(body)
    return PresetDocument(preset, body, "publisher's site")
