from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from contract_auditor.extraction import read_pdf_pages
from contract_auditor.policy import ClausePolicy, check_clauses
from contract_auditor.scanner import scan_clauses, scan_pdf

MakePdf = Callable[[str | None], bytes]
PRESETS = Path(__file__).resolve().parent.parent / "data" / "public_oem_presets"

SIEMENS_STYLE = [
    "4. Transfer of Risk\n4.1 Unless agreed otherwise, DDP (named place of destination) "
    "Incoterms 2020 shall apply.",
    "5. Payment\n5.1 Unless otherwise agreed, payments shall be due and payable no later than "
    "60 (sixty) days net. If payment is made within 14 (fourteen) days, the Customer is "
    "entitled to a 3 % (three percent) discount.\n7.7 The warranty period for defects of "
    "material and for services is three years from the date of acceptance.",
]


def test_scan_finds_values_with_page_and_section() -> None:
    scan = scan_clauses(SIEMENS_STYLE)

    assert scan.pages == 2
    assert scan.payment_days is not None and scan.payment_days.value == 60
    assert scan.payment_days.citation.page == 2
    assert scan.payment_days.citation.section.startswith("5.1")
    assert scan.early_payment_discount is not None
    assert (scan.early_payment_discount.value, scan.early_payment_discount.percent) == (14, 3.0)
    assert scan.warranty is not None and scan.warranty.value == 36
    assert scan.warranty.citation.section.startswith("7.7")
    assert scan.incoterm_default is not None and scan.incoterm_default.code == "DDP"
    assert scan.incoterm_default.citation.page == 1
    assert scan.spare_parts_years is None


def test_deviation_review_and_not_stated_are_kept_apart() -> None:
    bmw_style = [
        "7.5 Payment of Goods delivered will be made within the payment period agreed in the "
        "Supply Contract or in the Purchase Order.\n10.2 For all Goods the warranty period ends "
        "on the sooner of: a) the end-customer warranty or b) the fifth (5th) anniversary of "
        "the delivery date.\n14.1 Seller will provide Goods for use as spare parts for a "
        "period of fifteen (15) years following the end of production."
    ]
    scan = scan_clauses(bmw_style)
    checks = {c.field: c for c in check_clauses(scan, ClausePolicy())}

    assert checks["payment_days"].status == "review"
    assert checks["warranty"].status == "deviation"
    assert "up to 60 months" in checks["warranty"].detail
    assert checks["incoterm_default"].status == "not_stated"
    assert scan.spare_parts_years is not None and scan.spare_parts_years.value == 15


def test_policy_limits_decide_the_status() -> None:
    scan = scan_clauses(SIEMENS_STYLE)
    strict = {c.field: c.status for c in check_clauses(scan, ClausePolicy())}
    loose = check_clauses(scan, ClausePolicy(90, 48, ("DDP",)))

    assert strict == {
        "payment_days": "deviation",
        "warranty": "deviation",
        "incoterm_default": "deviation",
    }
    assert all(c.status == "ok" for c in loose)


def test_german_statutory_warranty_is_a_review_item() -> None:
    scan = scan_clauses(
        ["11. Die Dauer der Gewährleistungsfrist bestimmt sich nach der gesetzlichen Frist."]
    )
    assert scan.warranty is not None and scan.warranty.value is None
    status = {c.field: c.status for c in check_clauses(scan, ClausePolicy())}
    assert status["warranty"] == "review"


def test_scan_pdf_reads_a_real_pdf(make_pdf: MakePdf) -> None:
    pdf = make_pdf(
        "7. Payment Terms\nUnless otherwise agreed, the invoice shall be paid within 30 days "
        "after receipt of a duly issued invoice."
    )
    report = scan_pdf(pdf, "test.pdf")

    assert report.scan.payment_days is not None and report.scan.payment_days.value == 30
    assert report.scan.payment_days.citation.page == 1
    assert report.checks[0].status == "ok"
    assert report.runtime_ms >= 0


def test_two_column_page_is_read_column_by_column() -> None:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    left = "5. Payment\n" + "Invoices shall be paid within 45 days of receipt. " * 12
    right = "9. Other\n" + "Unrelated text that fills the right column of the page. " * 12
    page.insert_textbox(pymupdf.Rect(40, 40, 290, 800), left, fontsize=9)
    page.insert_textbox(pymupdf.Rect(320, 40, 570, 800), right, fontsize=9)
    pages = read_pdf_pages(doc.tobytes())
    doc.close()

    text = pages[0]
    assert text.index("5. Payment") < text.index("9. Other")
    assert "paid within 45 days" in " ".join(text.split())


# Real publisher PDFs, when present (python scripts/fetch_oem_presets.py). The expected values
# match the FLUX benchmark run (benchmarks/BENCHMARKS.md); CI skips these without the files.
EXPECTED = {
    "bosch_germany_en.pdf": {"payment_days": 30, "warranty": 36, "incoterm_default": "FCA"},
    "siemens_gpc_en.pdf": {"payment_days": 60, "warranty": 36, "incoterm_default": "DDP"},
    "zeiss_purchase_terms_en.pdf": {"payment_days": 45, "warranty": 12, "incoterm_default": None},
    "bmw_production_ipc_en.pdf": {"payment_days": None, "warranty": 60, "incoterm_default": "FCA"},
}


@pytest.mark.parametrize("filename", sorted(EXPECTED))
def test_real_public_terms(filename: str) -> None:
    path = PRESETS / filename
    if not path.is_file():
        pytest.skip(f"{filename} not downloaded")
    scan = scan_pdf(path.read_bytes(), filename).scan
    want = EXPECTED[filename]

    assert (scan.payment_days.value if scan.payment_days else None) == want["payment_days"]
    assert (scan.warranty.value if scan.warranty else None) == want["warranty"]
    assert (scan.incoterm_default.code if scan.incoterm_default else None) == want[
        "incoterm_default"
    ]
