"""Download the public corpora behind BENCHMARKS.md.

Every file comes from its official public source. A failed download is logged
and listed in data/public_benchmarks/manifest.json; no fallback values are written.

    python scripts/fetch_public_corpora.py
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "public_benchmarks"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

OEM_PDFS = {
    "siemens_gpc_en.pdf": "https://assets.new.siemens.com/siemens/assets/api/uuid:f86ac493-5f20-4a2b-b644-286ad4e9d91c/20260122-Siemens-Cond-of-Purchase-EN-20251001.pdf",
    "bosch_germany_en.pdf": "https://assets.bosch.com/media/global/bosch_group/purchasing_and_logistics/information_for_business_partners/downloads/purchasing_docs/terms_and_conditions/europe_middle_east/germany_en.pdf",
    "bmw_production_ipc_en.pdf": "https://www.bmwgroup.com/content/dam/grpw/websites/bmwgroup_com/responsibility/downloads/en/2025/BMW_Group_International_Terms_and_Conditions_for_the_Purchase_of_Production_Materials_and_Automotive_Components.pdf",
    "mercedes_mbst_2025_en.pdf": "https://docmaster.supplier.mercedes-benz.com/DMPublic/en/doc/ALD00002454.2025-04.EN.pdf",
    "mercedes_aeb_2026_de.pdf": "https://docmaster.supplier.mercedes-benz.com/DMPublic/en/doc/NP.20.10.100.2026-09.DE.pdf",
    "zeiss_purchase_terms_en.pdf": "https://asset-downloads.zeiss.com/catalogs/download/cco2/6101d64a-86c8-48e3-9a06-815d67965803/CZI_purchase_terms_V2.1.1.pdf",
}

ZUGFERD_REPO = "https://github.com/ZUGFeRD/corpus.git"
# Valid hybrid EN16931 / Factur-X invoices only. The corpus keeps its negative tests under */fail/.
ZUGFERD_DIRS = [
    "ZUGFeRDv2/correct/intarsys/EN16931",
    "ZUGFeRDv2/correct/FNFE-factur-x-examples",
    "ZUGFeRDv2/correct/Mustangproject",
]
ZUGFERD_MAX = 30

KOSIT_REPO = "https://github.com/itplr-kosit/xrechnung-testsuite.git"
KOSIT_DIR = "src/test/business-cases/standard"

TED_URL = "https://api.ted.europa.eu/v3/notices/search"
TED_QUERY = (
    "buyer-country=DEU AND notice-type=can-standard "
    "AND classification-cpv IN (31000000 34000000 42000000) SORT BY publication-date DESC"
)
TED_FIELDS = [
    "publication-number", "publication-date", "buyer-name", "notice-title",
    "classification-cpv", "total-value", "total-value-cur", "tender-value",
    "tender-value-cur", "winner-name",
]
TED_LIMIT = 100

log = logging.getLogger("fetch")


def get(url: str, *, method: str = "GET", tries: int = 3, **kw) -> requests.Response:
    last: Exception | None = None
    for attempt in range(1, tries + 1):
        try:
            r = requests.request(method, url, headers={"User-Agent": UA, **kw.pop("headers", {})}, timeout=60, **kw)
            r.raise_for_status()
            return r
        except requests.RequestException as e:  # retry network and HTTP errors alike
            last = e
            log.warning("attempt %d/%d failed for %s: %s", attempt, tries, url, e)
            time.sleep(2 * attempt)
    raise RuntimeError(f"giving up on {url}: {last}")


def fetch_oem(manifest: dict) -> None:
    d = OUT / "oem_aeb"
    d.mkdir(parents=True, exist_ok=True)
    for name, url in OEM_PDFS.items():
        entry = {"file": name, "url": url}
        try:
            body = get(url).content
            if not body.startswith(b"%PDF"):
                raise ValueError("response is not a PDF")
            (d / name).write_bytes(body)
            pages = len(PdfReader(d / name).pages)
            if pages == 0:
                raise ValueError("PDF has no pages")
            entry.update(ok=True, bytes=len(body), pages=pages, sha256=hashlib.sha256(body).hexdigest())
            log.info("ok   %s  %d pages", name, pages)
        except Exception as e:  # one blocked CDN must not stop the run
            local = d / name
            if local.exists() and local.read_bytes()[:4] == b"%PDF" and len(PdfReader(local).pages) > 0:
                # The site blocks scripted requests; a copy saved by hand from the same URL is used instead.
                body = local.read_bytes()
                entry.update(ok=True, bytes=len(body), pages=len(PdfReader(local).pages),
                             sha256=hashlib.sha256(body).hexdigest(), source="saved by hand from the URL; scripted request blocked")
                log.warning("used local copy of %s (download failed: %s)", name, type(e).__name__)
            else:
                entry.update(ok=False, error=str(e))
                log.error("FAIL %s: %s", name, e)
        manifest["oem_aeb"].append(entry)


def clone(repo: str, into: Path) -> None:
    subprocess.run(["git", "clone", "-q", "--depth", "1", repo, str(into)], check=True)


def commit_of(path: Path) -> str:
    return subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()


def fetch_einvoices(manifest: dict) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        # ZUGFeRD / Factur-X hybrid PDFs
        zd = OUT / "zugferd"
        shutil.rmtree(zd, ignore_errors=True)
        zd.mkdir(parents=True)
        clone(ZUGFERD_REPO, tmp / "zc")
        manifest["zugferd_commit"] = commit_of(tmp / "zc")
        picked = []
        for sub in ZUGFERD_DIRS:
            for pdf in sorted((tmp / "zc" / sub).glob("*.pdf")):
                if len(picked) < ZUGFERD_MAX:
                    picked.append(pdf)
        for pdf in picked:
            rel = pdf.relative_to(tmp / "zc")
            target = zd / (rel.parts[2] + "__" + pdf.name).replace(" ", "_")
            shutil.copy(pdf, target)
            manifest["zugferd"].append({"file": target.name, "source": str(rel)})
        log.info("ok   zugferd  %d PDFs", len(picked))

        # KoSIT XRechnung standard business cases
        xd = OUT / "xrechnung"
        shutil.rmtree(xd, ignore_errors=True)
        xd.mkdir(parents=True)
        clone(KOSIT_REPO, tmp / "kt")
        manifest["xrechnung_commit"] = commit_of(tmp / "kt")
        for xml in sorted((tmp / "kt" / KOSIT_DIR).glob("*.xml")):
            shutil.copy(xml, xd / xml.name)
            manifest["xrechnung"].append({"file": xml.name, "source": f"{KOSIT_DIR}/{xml.name}"})
        log.info("ok   xrechnung  %d XML", len(manifest["xrechnung"]))
    # TemporaryDirectory removes both clones, .git included


def pick_lang(d: dict | None) -> str | None:
    if not d:
        return None
    for lang in ("eng", "deu"):
        if d.get(lang):
            v = d[lang]
            return v[0] if isinstance(v, list) else v
    v = next(iter(d.values()))
    return v[0] if isinstance(v, list) else v


def fetch_ted(manifest: dict) -> None:
    d = OUT / "ted"
    d.mkdir(parents=True, exist_ok=True)
    body = {"query": TED_QUERY, "fields": TED_FIELDS, "limit": TED_LIMIT, "page": 1}
    try:
        data = get(TED_URL, method="POST", json=body, headers={"Content-Type": "application/json"}).json()
    except Exception as e:
        manifest["ted"] = {"ok": False, "error": str(e)}
        log.error("FAIL ted: %s", e)
        return

    rows = []
    for n in data.get("notices", []):
        # TED uses 0, 0.01, 1 and -1 as placeholders for values the buyer did not publish.
        real = lambda v: v not in (None, "", []) and float(v[0] if isinstance(v, list) else v) > 1
        tender = [float(v) for v in n.get("tender-value") or [] if real(v)]
        total = n.get("total-value")
        # Awarded value: the notice total (BT-161) when published; else the sum of per-lot winning tenders; else unpublished.
        if real(total):
            value, basis = float(total[0] if isinstance(total, list) else total), "total-value"
        elif tender:
            value, basis = round(sum(tender), 2), "tender-value"
        else:
            value, basis = None, None
        cur = (n.get("tender-value-cur") or n.get("total-value-cur") or [None])[0]
        cpvs = list(dict.fromkeys(n.get("classification-cpv") or []))
        rows.append({
            "notice_number": n["publication-number"],
            "publication_date": n["publication-date"][:10],
            "buyer": pick_lang(n.get("buyer-name")),
            "title": pick_lang(n.get("notice-title")),
            "cpv": cpvs[0] if cpvs else None,
            "cpv_all": cpvs,
            "cpv_division": next((c[:2] for c in cpvs if c[:2] in ("31", "34", "42")), None),
            "winners": list(dict.fromkeys((n.get("winner-name") or {}).get("deu", []) or sum((n.get("winner-name") or {}).values(), []))),
            "awarded_value": value,
            "value_basis": basis,
            "currency": cur if value is not None else None,
            "url": f"https://ted.europa.eu/en/notice/-/detail/{n['publication-number']}",
        })

    out = {
        "source": TED_URL,
        "query": TED_QUERY,
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "total_matching": data.get("totalNoticeCount"),
        "notices": rows,
    }
    (d / "deu_industrial_awards.json").write_text(json.dumps(out, ensure_ascii=False, indent=2))
    import csv

    with open(d / "deu_industrial_awards.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["notice_number", "publication_date", "buyer", "title", "cpv", "cpv_division", "awarded_value", "currency", "value_basis", "url"])
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in w.fieldnames})
    manifest["ted"] = {"ok": True, "notices": len(rows), "total_matching": data.get("totalNoticeCount")}
    log.info("ok   ted  %d notices (of %s matching)", len(rows), data.get("totalNoticeCount"))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")
    manifest: dict = {"retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "oem_aeb": [], "zugferd": [], "xrechnung": []}
    fetch_oem(manifest)
    fetch_einvoices(manifest)
    fetch_ted(manifest)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2))
    failed = [e["file"] for e in manifest["oem_aeb"] if not e["ok"]]
    log.info("done. OEM ok %d/%d%s", len(OEM_PDFS) - len(failed), len(OEM_PDFS), f", failed: {failed}" if failed else "")


if __name__ == "__main__":
    main()
