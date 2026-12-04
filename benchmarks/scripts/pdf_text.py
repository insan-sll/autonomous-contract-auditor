"""Deterministic page text for one- and two-column PDFs (pdfplumber).

A page is read as two columns only when a clear vertical gutter (a band at least
GUTTER_PT wide that almost no text row touches) runs down its middle third.
"""

from __future__ import annotations

import pdfplumber

GUTTER_PT = 6


def _gutter(page) -> float | None:
    chars = [c for c in page.chars if c["text"].strip()]
    if len(chars) < 200:
        return None
    lo, hi = int(page.width * 0.35), int(page.width * 0.65)
    rows: dict[int, list[tuple[float, float]]] = {}
    for c in chars:
        rows.setdefault(round(c["top"] / 3), []).append((c["x0"], c["x1"]))
    busy = [0] * (hi - lo)
    for spans in rows.values():
        hit = set()
        for a, b in spans:
            hit.update(range(max(lo, int(a - 1)), min(hi, int(b + 2))))
        for x in hit:
            busy[x - lo] += 1
    limit = max(1, len(rows) * 0.03)
    best, run, start = None, 0, 0
    for i, v in enumerate(busy):
        if v <= limit:
            if run == 0:
                start = i
            run += 1
            if run >= GUTTER_PT and (best is None or run > best[1]):
                best = (start, run)
        else:
            run = 0
    return lo + best[0] + best[1] / 2 if best else None


def page_texts(path) -> list[dict]:
    """Return [{'page': n, 'columns': 1|2, 'text': str}] in reading order."""
    out = []
    with pdfplumber.open(path) as pdf:
        for n, page in enumerate(pdf.pages, 1):
            x = _gutter(page)
            if x:
                left = page.crop((0, 0, x, page.height)).extract_text() or ""
                right = page.crop((x, 0, page.width, page.height)).extract_text() or ""
                out.append({"page": n, "columns": 2, "text": left + "\n" + right})
            else:
                out.append({"page": n, "columns": 1, "text": page.extract_text() or ""})
    return out
