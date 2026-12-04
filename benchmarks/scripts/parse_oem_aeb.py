"""Extract purchasing-term clauses from public OEM PDFs, with page and section citations,
then check them against a baseline policy. Rules only: no model, same input gives the same output.

    python scripts/parse_oem_aeb.py [--baseline scripts/policy_baseline.json]

Writes data/results/oem_clauses.json.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from pdf_text import page_texts  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "public_benchmarks" / "oem_aeb"
OUT = ROOT / "data" / "results" / "oem_clauses.json"

# Issuing entity and scope, read from each document's own first page (checked by hand once).
DOCS = {
    "siemens_gpc_en.pdf": {"oem": "Siemens", "issuer": "Siemens, S.A. (Spain)", "doc": "General Conditions of Purchase, status 2025-10-01", "lang": "en", "jurisdiction": "Spain"},
    "bosch_germany_en.pdf": {"oem": "Bosch", "issuer": "Robert Bosch GmbH", "doc": "Terms and Conditions of Purchase (Germany, English)", "lang": "en", "jurisdiction": "Germany"},
    "bmw_production_ipc_en.pdf": {"oem": "BMW", "issuer": "Bayerische Motoren Werke AG", "doc": "International Terms and Conditions for the Purchase of Production Materials (IPC), version 2022-12-01", "lang": "en", "jurisdiction": "Germany (international terms)"},
    "mercedes_mbst_2025_en.pdf": {"oem": "Mercedes-Benz", "issuer": "Mercedes-Benz AG", "doc": "Mercedes-Benz Special Terms (MBST) 2025", "lang": "en", "jurisdiction": "Germany"},
    "mercedes_aeb_2026_de.pdf": {"oem": "Mercedes-Benz", "issuer": "Mercedes-Benz AG", "doc": "Allgemeine Einkaufsbedingungen, Stand 10/26", "lang": "de", "jurisdiction": "Germany"},
    "zeiss_purchase_terms_en.pdf": {"oem": "ZEISS", "issuer": "ZEISS (US terms, references U.S. Government prime contracts)", "doc": "Terms & Conditions of Purchase V2.1.1", "lang": "en", "jurisdiction": "United States"},
}

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10, "twelve": 12, "fifteen": 15,
         "eighteen": 18, "fifth": 5, "twenty-four": 24, "thirty": 30, "sixty": 60, "ninety": 90,
         "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "zehn": 10, "fünfzehn": 15}
NUM = r"(\d{1,3}|" + "|".join(sorted(WORDS, key=len, reverse=True)) + r")(?:\s*\((?:[a-z-]+|\d{1,3}(?:st|nd|rd|th)?)\))?"
INCO = r"(EXW|FCA|FAS|FOB|CFR|CIF|CPT|CIP|DAP|DPU|DDP)"


def num(s: str) -> int:
    s = s.lower()
    return int(s) if s.isdigit() else WORDS[s]


def months(n: int, unit: str) -> int:
    return n * 12 if unit.lower().startswith(("year", "jahr")) else n


RULES: dict[str, list[re.Pattern]] = {
    "payment_days": [
        re.compile(r"(?:paid|payable|pay all valid invoices)[^.]{0,80}?(?:within|no later than)\s+" + NUM + r"\s*days", re.I),
        re.compile(r"(?:Zahlung|zahlbar|bezahlt)[^.]{0,80}?" + NUM + r"\s*Tag", re.I),
        re.compile(r"(Payment of Goods[^.]{0,80}?within the payment period agreed in the Supply Contract)", re.I),
    ],
    "early_payment_discount": [
        re.compile(r"within\s+" + NUM + r"\s*days,?[^.]{0,60}?(\d{1,2}(?:[.,]\d+)?)\s*%\s*(?:\([a-z ]+\)\s*)?discount", re.I),
    ],
    "warranty": [
        re.compile(r"(?:warranty period for defects of material[^.]{0,40}|limitation period for claims for defects)[^.]{0,60}?\b" + NUM + r"\s*(years?|months?)", re.I),
        re.compile(r"(?:standards|defects?)[^.]{0,40}?within\s+" + NUM + r"\s*(months?|years?)\s+after", re.I),
        re.compile(r"(Gewährleistungsfrist bestimmt sich nach der gesetzlichen)", re.I),
        re.compile(r"warranty period ends on the sooner of[^.]{0,200}?\b" + NUM + r"\s*anniversary", re.I),
    ],
    "incoterm_default": [
        re.compile(r"Unless (?:otherwise agreed|agreed otherwise)[^.]{0,40}?,\s*" + INCO + r"\b[^.]{0,60}?shall apply"),
        re.compile(r"prices are[^.]{0,60}?\(" + INCO + r"®?\s*Incoterms"),
        re.compile(r"Unless otherwise agreed[^.]{0,60}?deemed to be sold\s*[“\"]?" + INCO),
    ],
    "spare_parts_years": [
        re.compile(r"spare parts[^.]{0,120}?(?:at least|for)(?: a period of)?\s+" + NUM + r"\s*years", re.I),
        re.compile(r"Ersatzteil[^.]{0,120}?" + NUM + r"\s*Jahre", re.I),
    ],
    "tooling_owned_by_buyer": [
        re.compile(r"(?:tools?|Material)[^.]{0,80}?(?:owned by|ownership of all Material remains with|property of|Eigentum von)\s*(MBAG|ZEISS|the Customer|us|Mercedes)", re.I),
        re.compile(r"(?:Werkzeuge|Gegenstände|Formen|Modelle)[^.]{0,160}?bleiben Eigentum von (Mercedes)", re.I),
    ],
}

STANDARDS = {
    "IATF 16949": r"IATF\s*16949", "VDA": r"\bVDA\b", "ISO 9001": r"ISO\s*9001", "ISO 14001": r"ISO\s*14001",
    "ISO 45001": r"ISO\s*45001", "ISO 50001": r"ISO\s*50001", "REACH": r"\bREACH\b", "RoHS": r"\bRoHS\b",
    "RBA": r"\bRBA\b|Responsible Business Alliance", "Supplier code of conduct": r"Code of Conduct|Verhaltenskodex",
    "Conflict minerals": r"conflict minerals|Konfliktmineral", "Supply Chain Act (LkSG)": r"LkSG|Supply Chain (?:Due Diligence )?Act|Lieferkettensorgfalt",
    "Export control / sanctions": r"export control|sanction|Exportkontroll|Sanktion", "Audit rights": r"\baudit|\bAudits?\b",
    "TISAX / information security": r"TISAX|information security|Informationssicherheit",
}

HEADING = re.compile(r"^(?:(\d{1,2}(?:\.\d{1,2}){0,3})\.?|([A-Z])\.)\s+([A-ZÄÖÜ][^\n]{1,200})$")
MBST_HEADER = re.compile(r"Special Terms\s+(\d{2}/\d{2})\s*\|\s*([A-Z ]+?)\s+\d+\s*$")


def short_heading(num_: str, text: str) -> str:
    text = text.split(":")[0].strip()
    words = text.split()
    return f"{num_} {' '.join(words[:9])}{'…' if len(words) > 9 else ''}".strip()


def segment(pages: list[dict]) -> list[dict]:
    """Return [{'page', 'section', 'text'}], one entry per heading run, in reading order."""
    segs, section, part = [], "Preamble", ""
    for p in pages:
        buf: list[str] = []
        for line in p["text"].splitlines():
            line = line.strip()
            m = MBST_HEADER.search(line)
            if m:
                part = f"MBST {m.group(1)} {m.group(2).strip().title()} · "
                continue
            h = HEADING.match(line)
            if h:
                if buf:
                    segs.append({"page": p["page"], "section": part + section, "text": " ".join(buf)})
                    buf = []
                section = short_heading(h.group(1) or h.group(2) + ".", h.group(3))
            buf.append(line)
        if buf:
            segs.append({"page": p["page"], "section": part + section, "text": " ".join(buf)})
    for s in segs:
        s["text"] = re.sub(r"(\w)- (?=[a-zäöü])", r"\1", s["text"])  # join hyphenated line breaks
    return segs


def snippet(text: str, m: re.Match, width: int = 110) -> str:
    a, b = max(0, m.start() - 20), min(len(text), m.end() + 20)
    s = text[a:b].strip()
    if len(s) > width + 40:  # keep both the clause opening and the matched value
        s = s[:width // 2 + 20].rstrip() + " … " + s[-(width // 2 + 20):].lstrip()
    return ("…" if a else "") + s + ("…" if b < len(text) else "")


def extract(segs: list[dict]) -> dict:
    found: dict = {}
    for key, pats in RULES.items():
        for s in segs:
            for pat in pats:
                m = pat.search(s["text"])
                if not m:
                    continue
                cite = {"page": s["page"], "section": s["section"], "quote": snippet(s["text"], m)}
                if key == "payment_days":
                    if m.group(1).lower().startswith("payment of goods"):
                        found[key] = {"days": None, "basis": "set in the supply contract or purchase order", **cite}
                    else:
                        found[key] = {"days": num(m.group(1)), "basis": "stated", **cite}
                elif key == "early_payment_discount":
                    found[key] = {"days": num(m.group(1)), "percent": float(m.group(2).replace(",", ".")), **cite}
                elif key == "warranty":
                    if m.lastindex == 1 and "gesetzlich" in m.group(1):
                        found[key] = {"months": None, "basis": "statutory limitation period", **cite}
                    elif "anniversary" in m.group(0):
                        found[key] = {"months": num(m.group(1)) * 12, "basis": "upper limit: sooner of end-customer warranty or this anniversary", **cite}
                    else:
                        found[key] = {"months": months(num(m.group(1)), m.group(2)), "basis": "stated", **cite}
                elif key == "incoterm_default":
                    found[key] = {"code": m.group(1), **cite}
                elif key == "spare_parts_years":
                    found[key] = {"years": num(m.group(1)), **cite}
                elif key == "tooling_owned_by_buyer":
                    found[key] = {"value": True, **cite}
                break
            if key in found:
                break
    standards = {}
    for name, rx in STANDARDS.items():
        pat = re.compile(rx, re.I if name not in ("REACH", "VDA", "RBA", "RoHS") else 0)
        hits = [(s, m) for s in segs for m in [pat.search(s["text"])] if m]
        if hits:
            s, m = hits[0]
            standards[name] = {"mentions": len(hits), "page": s["page"], "section": s["section"]}
    found["compliance_standards"] = standards
    return found


def deviations(c: dict, base: dict) -> list[dict]:
    out = []

    def add(field, status, detail):
        out.append({"field": field, "status": status, "detail": detail})

    p = c.get("payment_days")
    if not p:
        add("payment_days", "not_stated", "No payment term in this document")
    elif p["days"] is None:
        add("payment_days", "review", "Payment period is set in the supply contract or purchase order")
    elif p["days"] > base["max_payment_days"]:
        add("payment_days", "deviation", f"Net {p['days']} vs baseline Net {base['max_payment_days']}")
    else:
        add("payment_days", "ok", f"Net {p['days']}")

    w = c.get("warranty")
    if not w:
        add("warranty", "not_stated", "No warranty period found")
    elif w["months"] is None:
        add("warranty", "review", "Refers to the statutory limitation period; no number stated")
    elif w["months"] > base["max_warranty_months"]:
        cap = "up to " if w["basis"].startswith("upper limit") else ""
        add("warranty", "deviation", f"{cap}{w['months']} months vs baseline {base['max_warranty_months']}")
    else:
        add("warranty", "ok", f"{w['months']} months")

    i = c.get("incoterm_default")
    if not i:
        add("incoterm_default", "not_stated", "No default Incoterm found")
    elif i["code"] not in base["accepted_incoterms"]:
        add("incoterm_default", "deviation", f"{i['code']} vs accepted {', '.join(base['accepted_incoterms'])}")
    else:
        add("incoterm_default", "ok", i["code"])

    missing = [s for s in base["required_standards"] if s not in c["compliance_standards"]]
    add("compliance_standards", "ok" if not missing else "review",
        "All required references present" if not missing else f"Not referenced: {', '.join(missing)}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", default=str(Path(__file__).parent / "policy_baseline.json"))
    base = json.loads(Path(ap.parse_args().baseline).read_text())

    docs = []
    for name, meta in DOCS.items():
        path = SRC / name
        if not path.exists():
            docs.append({"file": name, **meta, "status": "not_downloaded"})
            continue
        t0 = time.perf_counter()
        pages = page_texts(path)
        t1 = time.perf_counter()
        segs = segment(pages)
        clauses = extract(segs)
        devs = deviations(clauses, base)
        t2 = time.perf_counter()
        docs.append({
            "file": name, **meta, "status": "parsed", "pages": len(pages),
            "two_column_pages": sum(p["columns"] == 2 for p in pages),
            "chars": sum(len(p["text"]) for p in pages), "numbered_headings": len({s["section"] for s in segs}),
            "clauses": clauses, "deviations": devs,
            "runtime_ms": {"text": round((t1 - t0) * 1000, 1), "rules": round((t2 - t1) * 1000, 1), "total": round((t2 - t0) * 1000, 1)},
        })
        print(f"{name:32} {len(pages):3} pages  {docs[-1]['runtime_ms']['total']:8.1f} ms  "
              + "  ".join(f"{d['field']}={d['status']}" for d in devs))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"baseline": base, "documents": docs}, ensure_ascii=False, indent=2))
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
