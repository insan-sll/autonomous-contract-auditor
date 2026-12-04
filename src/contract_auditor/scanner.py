"""Deterministic clause scanner: no model, no API key.

Finds payment terms, warranty period, default Incoterm and spare-parts obligations in
purchasing terms with fixed rules, and keeps the page and numbered section for every hit.
The same rules run in the FLUX portfolio benchmarks (github.com/insan-sll/flux-port,
scripts/parse_oem_aeb.py). They match the wording of published OEM purchasing terms and
miss wording they have not seen: a field the rules do not find is reported as not stated.
"""

from __future__ import annotations

import re
import time

from contract_auditor.extraction import read_pdf_pages
from contract_auditor.policy import ClausePolicy, check_clauses
from contract_auditor.schemas import ClauseCitation, ClauseScan, ClauseScanReport, Finding

_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10, "twelve": 12,
    "fifteen": 15, "eighteen": 18, "twenty-four": 24, "thirty": 30, "sixty": 60, "ninety": 90,
    "fifth": 5, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "zehn": 10, "fünfzehn": 15,
}  # fmt: skip
_NUM = (
    r"(\d{1,3}|"
    + "|".join(sorted(_WORDS, key=len, reverse=True))
    + r")(?:\s*\((?:[a-z-]+|\d{1,3}(?:st|nd|rd|th)?)\))?"
)
_INCO = r"(EXW|FCA|FAS|FOB|CFR|CIF|CPT|CIP|DAP|DPU|DDP)"

_RULES: dict[str, list[re.Pattern[str]]] = {
    "payment_days": [
        re.compile(
            r"(?:paid|payable|pay all valid invoices)[^.]{0,80}?(?:within|no later than)\s+"
            + _NUM
            + r"\s*days",
            re.I,
        ),
        re.compile(r"(?:Zahlung|zahlbar|bezahlt)[^.]{0,80}?" + _NUM + r"\s*Tag", re.I),
        re.compile(
            r"(Payment of Goods[^.]{0,80}?within the payment period agreed in the Supply Contract)",
            re.I,
        ),
    ],
    "early_payment_discount": [
        re.compile(
            r"within\s+"
            + _NUM
            + r"\s*days,?[^.]{0,60}?(\d{1,2}(?:[.,]\d+)?)\s*%\s*(?:\([a-z ]+\)\s*)?discount",
            re.I,
        ),
    ],
    "warranty": [
        re.compile(
            r"(?:warranty period for defects of material[^.]{0,40}|"
            r"limitation period for claims for defects)[^.]{0,60}?\b"
            + _NUM
            + r"\s*(years?|months?)",
            re.I,
        ),
        re.compile(
            r"(?:standards|defects?)[^.]{0,40}?within\s+" + _NUM + r"\s*(months?|years?)\s+after",
            re.I,
        ),
        re.compile(r"(Gewährleistungsfrist bestimmt sich nach der gesetzlichen)", re.I),
        re.compile(
            r"warranty period ends on the sooner of[^.]{0,200}?\b" + _NUM + r"\s*anniversary", re.I
        ),
    ],
    "incoterm_default": [
        re.compile(
            r"Unless (?:otherwise agreed|agreed otherwise)[^.]{0,40}?,\s*"
            + _INCO
            + r"\b[^.]{0,60}?shall apply"
        ),
        re.compile(r"prices are[^.]{0,60}?\(" + _INCO + r"®?\s*Incoterms"),
        re.compile(r"Unless otherwise agreed[^.]{0,60}?deemed to be sold\s*[“\"]?" + _INCO),
    ],
    "spare_parts_years": [
        re.compile(
            r"spare parts[^.]{0,120}?(?:at least|for)(?: a period of)?\s+" + _NUM + r"\s*years",
            re.I,
        ),
        re.compile(r"Ersatzteil[^.]{0,120}?" + _NUM + r"\s*Jahre", re.I),
    ],
}

_HEADING = re.compile(r"^(?:(\d{1,2}(?:\.\d{1,2}){0,3})\.?|([A-Z])\.)\s+([A-ZÄÖÜ][^\n]{1,200})$")


def _num(s: str) -> int:
    s = s.lower()
    return int(s) if s.isdigit() else _WORDS[s]


def _months(n: int, unit: str) -> int:
    return n * 12 if unit.lower().startswith(("year", "jahr")) else n


def _heading(number: str, text: str) -> str:
    words = text.split(":")[0].split()
    return f"{number} {' '.join(words[:9])}{'…' if len(words) > 9 else ''}".strip()


def _segments(pages: list[str]) -> list[tuple[int, str, str]]:
    """(page, section heading, text) runs, one per numbered heading, in reading order."""
    segs: list[tuple[int, str, str]] = []
    section = "Preamble"
    for page_no, page in enumerate(pages, 1):
        buf: list[str] = []
        for raw in page.splitlines():
            line = " ".join(raw.split())
            h = _HEADING.match(line)
            if h:
                if buf:
                    segs.append((page_no, section, " ".join(buf)))
                    buf = []
                section = _heading(h.group(1) or h.group(2) + ".", h.group(3))
            buf.append(line)
        if buf:
            segs.append((page_no, section, " ".join(buf)))
    # Collapse layout spacing, then join words hyphenated across a line break.
    return [(p, s, re.sub(r"(\w)- (?=[a-zäöü])", r"\1", " ".join(t.split()))) for p, s, t in segs]


def _quote(text: str, m: re.Match[str], width: int = 110) -> str:
    a, b = max(0, m.start() - 20), min(len(text), m.end() + 20)
    s = text[a:b].strip()
    if len(s) > width + 40:  # keep both the clause opening and the matched value
        s = s[: width // 2 + 20].rstrip() + " … " + s[-(width // 2 + 20) :].lstrip()
    return ("…" if a else "") + s + ("…" if b < len(text) else "")


def _finding(key: str, m: re.Match[str], cite: ClauseCitation) -> Finding:
    if key == "payment_days":
        if m.group(1).lower().startswith("payment of goods"):
            return Finding(basis="set in the supply contract or purchase order", citation=cite)
        return Finding(value=_num(m.group(1)), unit="days", citation=cite)
    if key == "early_payment_discount":
        pct = float(m.group(2).replace(",", "."))
        return Finding(value=_num(m.group(1)), unit="days", percent=pct, citation=cite)
    if key == "warranty":
        if m.lastindex == 1 and "gesetzlich" in m.group(1):
            return Finding(basis="statutory limitation period", citation=cite)
        if "anniversary" in m.group(0):
            return Finding(
                value=_num(m.group(1)) * 12,
                unit="months",
                basis="upper limit: sooner of end-customer warranty or this anniversary",
                citation=cite,
            )
        return Finding(value=_months(_num(m.group(1)), m.group(2)), unit="months", citation=cite)
    if key == "incoterm_default":
        return Finding(code=m.group(1), citation=cite)
    return Finding(value=_num(m.group(1)), unit="years", citation=cite)  # spare_parts_years


def scan_clauses(pages: list[str]) -> ClauseScan:
    """Apply the rules to page texts (see extraction.read_pdf_pages). The first hit wins."""
    segs = _segments(pages)
    found: dict[str, Finding] = {}
    for key, patterns in _RULES.items():
        for page_no, section, text in segs:
            m = next((m for p in patterns if (m := p.search(text))), None)
            if m:
                cite = ClauseCitation(page=page_no, section=section, quote=_quote(text, m))
                found[key] = _finding(key, m, cite)
                break
    return ClauseScan(pages=len(pages), **found)


def scan_pdf(pdf_bytes: bytes, source: str, policy: ClausePolicy | None = None) -> ClauseScanReport:
    """Read a PDF, scan its clauses and check them against the policy. No model, no network."""
    policy = policy or ClausePolicy()
    start = time.perf_counter()
    scan = scan_clauses(read_pdf_pages(pdf_bytes))
    checks = check_clauses(scan, policy)
    return ClauseScanReport(
        source=source,
        scan=scan,
        checks=checks,
        policy=policy.limits(),
        runtime_ms=round((time.perf_counter() - start) * 1000, 1),
    )
