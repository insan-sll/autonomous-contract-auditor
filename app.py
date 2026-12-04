"""Streamlit front end for the contract auditor.

Uses the same extraction and policy code as the HTTP API. The model reads the contract once;
the policy check is plain Python, so changing a limit re-audits instantly without another
model call.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import streamlit as st

ROOT = Path(__file__).resolve().parent
SAMPLE_CONTRACT = ROOT / "data" / "sample_contract.pdf"

# Load the application code straight from this checkout. A copy installed into site-packages
# would not update when only the code changes, so the app could run a stale version.
sys.path.insert(0, str(ROOT / "src"))

from contract_auditor.extraction import (  # noqa: E402
    DocumentError,
    ExtractionError,
    GeminiContractExtractor,
    read_pdf_text,
)
from contract_auditor.policy import ClausePolicy, CompliancePolicy, audit, check_clauses  # noqa: E402
from contract_auditor.presets import (  # noqa: E402
    DISCLAIMER,
    Preset,
    PresetError,
    is_available,
    load_manifest,
    load_preset,
)
from contract_auditor.scanner import scan_pdf  # noqa: E402
from contract_auditor.schemas import ContractExtraction  # noqa: E402

st.set_page_config(page_title="Contract Compliance Auditor", layout="wide")
st.title("Contract Compliance Auditor")
st.write(
    "Two ways to audit purchasing terms. **1:** fixed rules scan real, publicly published OEM "
    "terms in one click, with page and section citations and no API key. **2:** a language "
    "model extracts a vendor contract's terms, then plain Python rules decide pass or fail."
)

# ---- 1. Rule-based clause scan: no model, no API key ------------------------------------

st.header("1. Scan real public OEM purchasing terms")
st.caption(DISCLAIMER)


def preset_label(p: Preset) -> str:
    if p.fetch == "local":  # the publisher blocks automated downloads
        name = p.id.replace("-", " ").upper()
        return f"{name} (Manual upload — publisher blocks automated downloads)"
    return f"{p.title} · {p.jurisdiction}"


presets = load_manifest()
pick_col, upload_col = st.columns([3, 2])
preset = pick_col.selectbox(
    "Load Real Public OEM Contract", presets, format_func=preset_label, key="preset"
)
own_pdf = upload_col.file_uploader("…or scan your own PDF", type=["pdf"], key="scan_upload")
manual_only = own_pdf is None and preset.fetch == "local" and not is_available(preset)
if manual_only:
    st.info(
        f"{urlparse(preset.url).netloc.removeprefix('www.')} blocks automated server downloads. "
        "Open the "
        f"[official PDF]({preset.url}) in your browser, save it, and drop it into the PDF "
        "uploader beside this panel to run the same deterministic clause scan."
    )

with st.expander("Example policy for the scan"):
    p1, p2, p3 = st.columns(3)
    max_pay = p1.slider("Maximum payment days", 0, 120, 30, 5, key="scan_pay")
    max_war = p2.slider("Maximum warranty (months)", 0, 72, 24, 6, key="scan_war")
    incoterms = p3.multiselect(
        "Accepted default Incoterms",
        ["EXW", "FCA", "FAS", "FOB", "CPT", "CIP", "DAP", "DPU", "DDP"],
        default=["EXW", "FCA"],
        key="scan_inco",
    )
clause_policy = ClausePolicy(int(max_pay), int(max_war), tuple(incoterms))

if st.button("Scan clauses", type="primary", key="scan_clauses", disabled=manual_only):
    st.session_state.pop("clause_scan", None)
    try:
        if own_pdf is not None:
            source, scan_bytes, note = own_pdf.name, own_pdf.getvalue(), ""
        else:
            with st.spinner(f"Loading {preset.title} from the publisher..."):
                doc = load_preset(preset)
            source, scan_bytes = preset.title, doc.pdf_bytes
            note = (
                f"Loaded from the {doc.origin}; SHA-256 matches the manifest."
                if doc.matches_manifest
                else f"Loaded from the {doc.origin}. The publisher has changed this PDF since the "
                "manifest was recorded, so the figures may differ from the README."
            )
        report = scan_pdf(scan_bytes, source, clause_policy)
        st.session_state["clause_scan"] = (report.scan, source, note)
    except PresetError:
        # The detailed reason is logged on the server; the page never shows server paths.
        st.warning(
            f"Could not download {preset.title} from the publisher right now. Try again later, "
            "or upload the PDF beside this panel."
        )
    except DocumentError as exc:
        st.warning(str(exc))

clause_scan = st.session_state.get("clause_scan")
if clause_scan is not None:
    scan, source, note = clause_scan
    checks = {c.field: c for c in check_clauses(scan, clause_policy)}
    deviations = [c for c in checks.values() if c.status == "deviation"]
    st.markdown(f"**{source}** · {scan.pages} pages · {len(deviations)} deviation(s)")
    if note:
        st.caption(note)
    labels = {
        "payment_days": "Payment",
        "early_payment_discount": "Early-payment discount",
        "warranty": "Warranty",
        "incoterm_default": "Default Incoterm",
        "spare_parts_years": "Spare parts",
    }
    rows = []
    for key, label in labels.items():
        f = getattr(scan, key)
        if f is None:
            found, cite = "not stated", ""
        else:
            found = f.code or (
                f"{f.value} {f.unit}" + (f", {f.percent:g}%" if f.percent else "")
                if f.value is not None
                else f.basis
            )
            cite = f"p.{f.citation.page} · {f.citation.section}"
        check = checks.get(key)
        rows.append(
            {
                "Clause": label,
                "Found": found,
                "Check": f"{check.status}: {check.detail}" if check else "",
                "Citation": cite,
            }
        )
    st.dataframe(rows, hide_index=True)
    with st.expander("Quoted text"):
        for key, label in labels.items():
            f = getattr(scan, key)
            if f is not None:
                st.markdown(f"**{label}** (p.{f.citation.page}): {f.citation.quote}")

st.divider()

# ---- 2. LLM extraction + policy rules: needs a Gemini API key ----------------------------

st.header("2. Audit a vendor contract with the language model")
st.write(
    "Upload a vendor contract as a text-based PDF. A language model extracts the commercial "
    "terms, then plain Python rules decide whether the contract meets your procurement policy."
)

api_key = os.environ.get("GEMINI_API_KEY")
if not api_key:
    st.error("GEMINI_API_KEY is not set. Add it to the environment or to Streamlit secrets.")
    st.stop()

model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")


@st.cache_resource
def get_extractor(key: str, model_name: str) -> GeminiContractExtractor:
    return GeminiContractExtractor(api_key=key, model=model_name)


with st.sidebar:
    st.header("Procurement policy")
    max_terms = st.number_input("Maximum payment terms (days)", min_value=0, value=30, step=5)
    max_lead = st.number_input("Maximum lead time (days)", min_value=0, value=21, step=1)
    st.caption("Changing a limit updates the result below without calling the model again.")

policy = CompliancePolicy(max_payment_terms_days=int(max_terms), max_lead_time_days=int(max_lead))

uploaded = st.file_uploader("Vendor contract (PDF)", type=["pdf"])
if st.button("Use the bundled sample contract", key="use_sample"):
    st.session_state["contract"] = ("sample_contract.pdf", SAMPLE_CONTRACT.read_bytes())
    st.session_state.pop("extraction", None)
elif uploaded is not None:
    candidate = (uploaded.name, uploaded.getvalue())
    if st.session_state.get("contract") != candidate:
        st.session_state["contract"] = candidate
        st.session_state.pop("extraction", None)

contract: tuple[str, bytes] | None = st.session_state.get("contract")
if contract is None:
    st.info("Upload a contract, or use the bundled sample to see how it works.")
    st.stop()

name, pdf_bytes = contract
fingerprint = hashlib.sha256(pdf_bytes).hexdigest()[:8]
st.caption(f"Selected: {name} ({len(pdf_bytes) / 1024:.0f} KB, id {fingerprint})")

if st.button("Run audit", type="primary", key="run_audit"):
    with st.spinner("Reading the contract..."):
        try:
            text = read_pdf_text(pdf_bytes)
            extractor = get_extractor(api_key, model)
            st.session_state["extraction"] = extractor.extract(text)
            st.session_state["extracted_with"] = getattr(extractor, "last_model", None)
        except DocumentError as exc:
            st.error(str(exc))
        except ExtractionError as exc:
            reason = str(exc) if "overloaded" in str(exc) else "Check the API key and try again."
            st.error(f"The model could not extract this contract. {reason}")

extraction: ContractExtraction | None = st.session_state.get("extraction")
if extraction is None:
    st.stop()

report = audit(extraction, policy)

if report.is_compliant:
    st.success("Compliant: the contract meets every policy limit.")
else:
    st.error(f"Not compliant: {len(report.violations)} policy violation(s).")
    for violation in report.violations:
        st.write(f"- **{violation.rule.replace('_', ' ').title()}:** {violation.message}")

for warning in report.warnings:
    st.warning(f"Needs review: {warning}")

st.subheader("Extracted terms")
used = st.session_state.get("extracted_with")
if used:
    st.caption(f"Extracted with {used}.")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Vendor", extraction.vendor_name)
c2.metric("Payment terms", f"{extraction.payment_terms_days} days")
c3.metric("Lead time", f"{extraction.lead_time_days} days")
c4.metric("Contract value", f"${extraction.total_contract_value_usd:,.2f}")

if extraction.line_items:
    st.dataframe(
        [
            {
                "description": item.description,
                "quantity": item.quantity,
                "unit_price_usd": item.unit_price_usd,
                "line_total_usd": item.line_total_usd,
            }
            for item in extraction.line_items
        ],
        hide_index=True,
    )
