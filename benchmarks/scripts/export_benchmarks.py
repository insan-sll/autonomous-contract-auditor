"""Collect the measured results into lib/data/realBenchmarks.json (for the site) and BENCHMARKS.md (for GitHub).

Every number here is read from data/results/*.json, written by the three benchmark scripts.

    python scripts/export_benchmarks.py
"""

from __future__ import annotations

import json
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "data" / "results"
MANIFEST = ROOT / "data" / "public_benchmarks" / "manifest.json"
OUT_JSON = ROOT / "lib" / "data" / "realBenchmarks.json"
OUT_MD = ROOT / "BENCHMARKS.md"


def load(name: str) -> dict:
    return json.loads((RES / name).read_text())


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def eur(x: float) -> str:
    return f"€{x:,.0f}"


def main() -> None:
    man = json.loads(MANIFEST.read_text())
    oem = load("oem_clauses.json")
    zb = load("zugferd_benchmark.json")
    z, x = zb["zugferd"], zb["xrechnung"]
    ted = load("ted_analysis.json")

    parsed = [d for d in oem["documents"] if d["status"] == "parsed"]
    contract = {
        "module": "Contract Auditor",
        "baseline": {k: v for k, v in oem["baseline"].items() if not k.startswith("_")},
        "documents": [{
            "oem": d["oem"], "issuer": d["issuer"], "doc": d["doc"], "lang": d["lang"], "jurisdiction": d["jurisdiction"], "pages": d["pages"],
            "source_note": next((e.get("source") for e in man["oem_aeb"] if e["file"] == d["file"]), None),
            "sha256": next((e.get("sha256") for e in man["oem_aeb"] if e["file"] == d["file"]), None),
            "runtime_ms": d["runtime_ms"]["total"],
            "clauses": {k: {kk: vv for kk, vv in v.items()} for k, v in d["clauses"].items() if k != "compliance_standards"},
            "standards": {k: {"page": v["page"], "section": v["section"]} for k, v in d["clauses"]["compliance_standards"].items()},
            "deviations": d["deviations"],
        } for d in parsed],
        "not_downloaded": [d["file"] for d in oem["documents"] if d["status"] != "parsed"],
        "pages_parsed": sum(d["pages"] for d in parsed),
        "total_runtime_ms": round(sum(d["runtime_ms"]["total"] for d in parsed), 1),
    }
    invoice = {
        "module": "Invoice Pipeline",
        "zugferd": {k: z[k] for k in ("documents", "field_accuracy", "field_matches", "overall_field_accuracy",
                                       "documents_all_fields_correct", "xml_invariant_pass", "visual_invariant_pass",
                                       "latency_ms_visual", "by_language", "known_misses", "method_note", "initial_rule_set")},
        "xrechnung": {k: x[k] for k in ("documents", "by_syntax", "invariant_checks", "invariant_checks_passed",
                                         "documents_all_invariants_ok", "median_ms")},
    }
    spend = {"module": "Spend analytics", "related_project": "Supply Chain SQL Analytics", **{k: ted[k] for k in (
        "source", "retrieved_at", "notices", "total_matching", "window", "valued_notices", "unvalued_notices",
        "total_awarded_eur", "median_award_eur", "largest_award", "top10_award_share", "buyers", "buyer_hhi",
        "top_buyers", "top_winners", "by_cpv_division")}}

    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "corpora_retrieved_at": man["retrieved_at"],
        "commits": {"zugferd_corpus": man.get("zugferd_commit"), "xrechnung_testsuite": man.get("xrechnung_commit")},
        "contractAuditor": contract, "invoicePipeline": invoice, "spendAnalytics": spend,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n")

    # ---------- BENCHMARKS.md ----------
    py = platform.python_version()
    pkgs = subprocess.run(["python3", "-c", "import pypdf, pdfplumber, requests; print(f'pypdf {pypdf.__version__}, pdfplumber {pdfplumber.__version__}, requests {requests.__version__}')"],
                          capture_output=True, text=True).stdout.strip()
    L: list[str] = []
    a = L.append
    a("# Benchmarks on real public data\n")
    a("Every number on this page comes from running the scripts in `scripts/` on public documents. "
      "Nothing is simulated. Rules only: no language model is used in these runs, so the same input gives the same output.\n")
    a(f"Corpora retrieved {man['retrieved_at'][:10]}. Python {py}; {pkgs}.\n")
    a("## Reproduce\n")
    a("Run from the folder that contains this file. Public copy, with every script: "
      "[insan-sll/autonomous-contract-auditor/benchmarks](https://github.com/insan-sll/autonomous-contract-auditor/tree/main/benchmarks).\n")
    a("```bash\npip install pypdf pdfplumber requests\npython scripts/fetch_public_corpora.py   # downloads into data/public_benchmarks/ (git-ignored)\n"
      "python scripts/parse_oem_aeb.py\npython scripts/benchmark_zugferd.py\npython scripts/analyze_ted_awards.py\npython scripts/export_benchmarks.py     # writes lib/data/realBenchmarks.json and this file\n```\n")

    a("## Corpora\n")
    a("| Set | Source | Files |\n|---|---|---|")
    ok = [e for e in man["oem_aeb"] if e["ok"]]
    hand = sum(e.get("source", "").startswith("saved by hand") for e in ok)
    a(f"| OEM purchasing terms | Official PDFs from Siemens, Bosch, BMW, Mercedes-Benz, ZEISS | {len(ok)} of {len(man['oem_aeb'])} available"
      f"{f' ({hand} saved by hand)' if hand else ''}, {sum(e['pages'] for e in ok)} pages |")
    a(f"| ZUGFeRD / Factur-X | [ZUGFeRD/corpus](https://github.com/ZUGFeRD/corpus) @ `{(man.get('zugferd_commit') or '')[:7]}`, valid examples only | {len(man['zugferd'])} hybrid PDFs |")
    a(f"| XRechnung | [itplr-kosit/xrechnung-testsuite](https://github.com/itplr-kosit/xrechnung-testsuite) @ `{(man.get('xrechnung_commit') or '')[:7]}`, standard business cases | {len(man['xrechnung'])} XML |")
    a(f"| EU procurement awards | TED Search API v3, German buyers, contract award notices, CPV 31/34/42 | {ted['notices']} notices ({ted['window']['from']} to {ted['window']['to']}) |\n")
    for e in man["oem_aeb"]:
        if e.get("source", "").startswith("saved by hand"):
            a(f"`{e['file']}` was saved by hand from its official URL, because the site blocks scripted downloads. SHA-256 `{e['sha256'][:16]}…`.\n")
        if not e["ok"]:
            host = e["url"].split("/")[2]
            a(f"Not downloaded: `{e['file']}`. The connection to {host} was refused from the environment these scripts ran in. "
              "No values were filled in for it; run the fetch script from another network to include it.\n")

    a("## 1. OEM purchasing terms → Contract Auditor\n")
    b = contract["baseline"]
    a(f"Clauses are found with fixed rules on page text, with the page and numbered section kept for every hit. "
      f"They are then checked against an example supplier policy (`scripts/policy_baseline.json`): "
      f"payment within {b['max_payment_days']} days, warranty up to {b['max_warranty_months']} months, default Incoterm in {', '.join(b['accepted_incoterms'])}.\n")
    a("| Document | Pages | Payment | Warranty | Default Incoterm | Parse time |\n|---|---|---|---|---|---|")
    for d in contract["documents"]:
        c = d["clauses"]
        pd = c.get("payment_days")
        pay = "not stated" if not pd else (f"Net {pd['days']} (p.{pd['page']})" if pd["days"] else f"set in supply contract (p.{pd['page']})")
        if "early_payment_discount" in c:
            e = c["early_payment_discount"]
            pay += f", {e['percent']:g}% if paid in {e['days']} days"
        w = c.get("warranty")
        war = "not stated" if not w else (f"{'up to ' if 'upper limit' in w['basis'] else ''}{w['months']} months (p.{w['page']})" if w["months"] else f"statutory (p.{w['page']})")
        inc = f"{c['incoterm_default']['code']} (p.{c['incoterm_default']['page']})" if "incoterm_default" in c else "not stated"
        a(f"| {d['oem']}: {d['doc']} | {d['pages']} | {pay} | {war} | {inc} | {d['runtime_ms']:.0f} ms |")
    a("")
    devs = [(d["oem"], v) for d in contract["documents"] for v in d["deviations"] if v["status"] == "deviation"]
    a(f"Deviations from the example policy: {len(devs)}. " + "; ".join(f"{o} {v['field'].replace('_', ' ')}: {v['detail']}" for o, v in devs) + ".\n")
    a(f"{contract['pages_parsed']} pages parsed in {contract['total_runtime_ms'] / 1000:.1f} s total. "
      "Notes: the Siemens document is issued by Siemens, S.A. (Spain); its default Incoterm is DDP or DAP depending on where the supplier sits (the citation quotes the condition). "
      "BMW's IPC leave the payment period to the supply contract and cap warranty at the sooner of the end-customer warranty or five years. The ZEISS terms are US terms. The Mercedes-Benz Special Terms supplement other contracts, so payment and Incoterm are not stated there; the Mercedes AEB ties warranty to the statutory period.\n")

    a("## 2. E-invoices → Invoice Pipeline\n")
    a("Each hybrid ZUGFeRD / Factur-X PDF holds the invoice twice: as printed text and as an embedded CII XML file. "
      "The XML is taken as ground truth. A rule-based extractor reads only the printed text (German, English and French labels) and is scored per field.\n")
    a("| Field | Correct | Accuracy |\n|---|---|---|")
    for f, n in z["field_matches"].items():
        a(f"| `{f}` | {n} / {z['documents']} | {pct(z['field_accuracy'][f])} |")
    a(f"| **All five fields** | **{z['documents_all_fields_correct']} / {z['documents']} invoices** | **{pct(z['overall_field_accuracy'])} of fields** |\n")
    a(f"Median {z['latency_ms_visual']['median']} ms per invoice for the visual extraction (p95 {z['latency_ms_visual']['p95']} ms). "
      f"The embedded XML of all {z['xml_invariant_pass']} of {z['documents']} invoices passes the totals check (net + tax = gross, within €0.02).\n")
    a("Misses, kept as they are:\n")
    for m in z["known_misses"]:
        a(f"- `{m['file']}`, `{m['field']}`: XML says `{m['truth']}`, printed page gives `{m['visual']}`.")
    a("")
    a(f"Honest caveat: {z['method_note']}\n")
    a(f"XRechnung: {x['documents']} KoSIT test invoices ({x['by_syntax']['UBL']} UBL, {x['by_syntax']['CII']} CII). "
      f"{x['invariant_checks_passed']} of {x['invariant_checks']} arithmetic checks pass "
      "(line sum = line total, line total − allowances + charges = tax basis, tax basis + tax = gross; €0.02 tolerance). "
      f"Median {x['median_ms']} ms per file.\n")

    a("## 3. Public procurement awards → spend analytics (the problem behind Supply Chain SQL Analytics)\n")
    a(f"The {ted['notices']} most recent German contract award notices for electrical equipment (CPV 31), transport equipment (34) and industrial machinery (42), "
      f"published {ted['window']['from']} to {ted['window']['to']} (out of {ted['total_matching']:,} matching notices on TED). "
      f"{ted['valued_notices']} publish an awarded value; {ted['unvalued_notices']} do not and are left out of the totals, not estimated.\n")
    a(f"- Total awarded: {eur(ted['total_awarded_eur'])}; median award {eur(ted['median_award_eur'])}.")
    a(f"- The 10 largest awards hold {pct(ted['top10_award_share'])} of the value. Buyer concentration (HHI): {ted['buyer_hhi']:,.0f} across {ted['buyers']} buyers.")
    la = ted["largest_award"]
    a(f"- Largest: {eur(la['eur'])}, {la['buyer']} (notice {la['notice']}).\n")
    a("| CPV division | Notices | With value | Awarded |\n|---|---|---|---|")
    for d in ted["by_cpv_division"]:
        a(f"| {d['division']} {d['label']} | {d['notices']} | {d['valued']} | {eur(d['eur'])} |")
    a("\n| Top buyers by awarded value | Share |\n|---|---|")
    for t in ted["top_buyers"][:5]:
        a(f"| {t['buyer']} | {pct(t['share'])} |")
    a("\nA 4-day window is a snapshot, not a market view. Rerun the fetch script for a fresh one.\n")
    OUT_MD.write_text("\n".join(L))
    print(f"wrote {OUT_JSON.relative_to(ROOT)} and {OUT_MD.name}")


if __name__ == "__main__":
    main()
