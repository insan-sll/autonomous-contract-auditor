"""PDF text extraction and LLM-based structured field extraction."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any, Protocol

import pymupdf
from pydantic import ValidationError

from contract_auditor.schemas import ContractExtraction

EXTRACTION_PROMPT = (
    "Extract the requested fields from the vendor contract below. "
    "Use only information stated in the contract.\n\n"
    "Contract text:\n{contract_text}"
)


# JSON-schema responses (response_mime_type + response_schema) are only available on the
# v1beta endpoint. Set it explicitly so a change in the SDK's default cannot break extraction.
GEMINI_API_VERSION = "v1beta"

# Gemini answers 429/5xx when it is overloaded ("503 UNAVAILABLE: high demand"). Those are
# retried after a pause, then sent once more to a lighter fallback model. Other errors are not.
TRANSIENT_CODES = {429, 500, 502, 503, 504}
RETRY_DELAYS_SECONDS = (3.0, 8.0)
DEFAULT_FALLBACK_MODEL = "gemini-2.5-flash-lite"


def generate_with_retries(
    generate: Callable[[str], str | None],
    model: str,
    fallback: str | None,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[str | None, str]:
    """Call generate(model), retrying overload errors; returns (text, model that answered)."""
    attempts: list[tuple[str, float | None]] = [(model, d) for d in (*RETRY_DELAYS_SECONDS, None)]
    if fallback and fallback != model:
        attempts.append((fallback, None))
    for i, (name, delay) in enumerate(attempts):
        try:
            return generate(name), name
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code not in TRANSIENT_CODES:
                raise ExtractionError(f"Model request failed: {exc}") from exc
            if i == len(attempts) - 1:
                status = getattr(exc, "status", "") or ""
                raise ExtractionError(
                    f"Gemini is overloaded right now ({code} {status}) and did not answer after "
                    f"{len(attempts)} tries. Wait a minute and try again."
                ) from exc
            if delay:
                sleep(delay)
    raise AssertionError("unreachable")


class DocumentError(ValueError):
    """The uploaded document cannot be processed (corrupt, encrypted or image-only)."""


class ExtractionError(RuntimeError):
    """The model call failed or returned data that does not match the schema."""


class ContractExtractor(Protocol):
    def extract(self, contract_text: str) -> ContractExtraction: ...


def read_pdf_text(pdf_bytes: bytes) -> str:
    """Return the text layer of a PDF held in memory."""
    try:
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:  # type: ignore[no-untyped-call]
            if doc.needs_pass:
                raise DocumentError("The PDF is password-protected.")
            text = "".join(page.get_text() for page in doc)
    except DocumentError:
        raise
    except Exception as exc:  # PyMuPDF raises several unrelated types for bad input
        raise DocumentError("The file is not a readable PDF.") from exc

    if not text.strip():
        raise DocumentError(
            "The PDF has no text layer. Scanned contracts need OCR before they can be audited."
        )
    return text


# Two-column detection: a vertical band at least this wide (PDF points) in the middle third of
# the page that almost no text row touches is read as a gutter between columns.
_GUTTER_PT = 6


def _gutter_x(page: pymupdf.Page) -> float | None:
    words = [w for w in page.get_text("words") if str(w[4]).strip()]  # type: ignore[no-untyped-call]
    if len(words) < 40:
        return None
    width = float(page.rect.width)
    lo, hi = int(width * 0.35), int(width * 0.65)
    rows: dict[int, list[tuple[float, float]]] = {}
    for w in words:
        rows.setdefault(round(float(w[1]) / 3), []).append((float(w[0]), float(w[2])))
    busy = [0] * (hi - lo)
    for spans in rows.values():
        hit: set[int] = set()
        for a, b in spans:
            hit.update(range(max(lo, int(a - 1)), min(hi, int(b + 2))))
        for x in hit:
            busy[x - lo] += 1
    limit = max(1.0, len(rows) * 0.03)
    best: tuple[int, int] | None = None
    run = start = 0
    for i, v in enumerate(busy):
        if v <= limit:
            if run == 0:
                start = i
            run += 1
            if run >= _GUTTER_PT and (best is None or run > best[1]):
                best = (start, run)
        else:
            run = 0
    return lo + best[0] + best[1] / 2 if best else None


def read_pdf_pages(pdf_bytes: bytes) -> list[str]:
    """Return the text of each page in reading order, reading two-column pages column by column.

    Used by the rule-based clause scanner, which cites page numbers, so pages stay separate.
    """
    pages: list[str] = []
    try:
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:  # type: ignore[no-untyped-call]
            if doc.needs_pass:
                raise DocumentError("The PDF is password-protected.")
            for page in doc:
                x = _gutter_x(page)
                if x is None:
                    pages.append(page.get_text(sort=True))
                    continue
                r = page.rect
                left = page.get_text(clip=pymupdf.Rect(r.x0, r.y0, x, r.y1), sort=True)  # type: ignore[no-untyped-call]
                right = page.get_text(clip=pymupdf.Rect(x, r.y0, r.x1, r.y1), sort=True)  # type: ignore[no-untyped-call]
                pages.append(f"{left}\n{right}")
    except DocumentError:
        raise
    except Exception as exc:  # PyMuPDF raises several unrelated types for bad input
        raise DocumentError("The file is not a readable PDF.") from exc

    if not any(p.strip() for p in pages):
        raise DocumentError(
            "The PDF has no text layer. Scanned contracts need OCR before they can be audited."
        )
    return pages


class GeminiContractExtractor:
    """Calls Gemini with the Pydantic schema as a strict response schema."""

    def __init__(
        self,
        api_key: str,
        model: str,
        fallback_model: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        from google import genai
        from google.genai import types

        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(api_version=GEMINI_API_VERSION),
        )
        self._model = model
        # Used only when the main model is overloaded; GEMINI_FALLBACK_MODEL="" disables it.
        self._fallback = fallback_model or (
            os.environ.get("GEMINI_FALLBACK_MODEL", DEFAULT_FALLBACK_MODEL) or None
        )
        self._sleep = sleep
        self.last_model: str | None = None  # the model that produced the last extraction

    def _generate(self, model: str, contents: Any) -> str | None:
        from google.genai import types

        response = self._client.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=ContractExtraction,
                temperature=0.0,
            ),
        )
        text: str | None = response.text
        return text

    def extract(self, contract_text: str) -> ContractExtraction:
        contents = EXTRACTION_PROMPT.format(contract_text=contract_text)
        text, self.last_model = generate_with_retries(
            lambda m: self._generate(m, contents), self._model, self._fallback, self._sleep
        )
        if not text:
            raise ExtractionError("Model returned an empty response.")
        try:
            return ContractExtraction.model_validate_json(text)
        except ValidationError as exc:
            raise ExtractionError("Model output did not match the contract schema.") from exc
