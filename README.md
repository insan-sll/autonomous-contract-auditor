# Contract Compliance Auditor

A FastAPI service that reads a vendor contract PDF, extracts the commercial terms into a typed schema, and checks them against procurement policy.

Live demo: [insan-contract-auditor.streamlit.app](https://insan-contract-auditor.streamlit.app)

## Two modes

| Mode | Input | Needs | Decides with |
|---|---|---|---|
| **Rule-based clause scan** | Real, publicly published OEM purchasing terms (one-click presets) or any PDF | Nothing: no API key, no model | Fixed rules, with page and section citations |
| **LLM audit** | A vendor contract PDF | `GEMINI_API_KEY` | Gemini extracts, Python policy rules decide |

### Rule-based clause scan of public OEM terms

The scanner finds four clauses in purchasing terms and cites the PDF page and numbered section for each: payment terms (with early-payment discount), warranty period, default Incoterm, and spare-parts obligation. It then checks them against an example supplier policy (Net 30, 24 months, EXW or FCA, all adjustable). Each field gets one status:

- `deviation`: the document states a value outside the policy.
- `review`: the document sets the value elsewhere, for example "the payment period agreed in the Supply Contract", or by reference to statutory law.
- `not_stated`: the rules did not find the clause. They match the wording of the documents below and can miss wording they have not seen.

The rules are the ones used in the [FLUX benchmarks](benchmarks/BENCHMARKS.md), whose scripts and results are in [`benchmarks/`](benchmarks/). On the presets they give the same values, pages and sections there.

| Preset | Issuer, jurisdiction | Pages | Payment | Warranty | Default Incoterm |
|---|---|---|---|---|---|
| `bosch-germany` | Robert Bosch GmbH, Germany | 5 | Net 30 | 36 months | FCA |
| `siemens-gpc` | Siemens, S.A., Spain | 5 | Net 60, 3% within 14 days | 36 months | DDP |
| `mercedes-aeb` | Mercedes-Benz AG, Germany (German text) | 3 | not stated | statutory (review) | not stated |
| `zeiss-terms` | ZEISS, United States | 6 | Net 45 | 12 months | not stated |
| `bmw-ipc` | BMW AG, Germany (international terms) | 21 | per supply contract (review) | up to 60 months | FCA |

`data/public_oem_presets/manifest.json` records each document's title, issuer, jurisdiction, source URL and SHA-256. The PDFs themselves are not committed: the app downloads each one from the publisher on first use, caches it, and reports whether it still matches the recorded checksum. bmwgroup.com blocks scripted downloads, so for BMW save the PDF from its URL in the manifest as `data/public_oem_presets/bmw_production_ipc_en.pdf`; a local copy always takes precedence.

```bash
python scripts/fetch_oem_presets.py                     # download and verify all presets
curl http://127.0.0.1:8000/presets                       # list them
curl http://127.0.0.1:8000/presets/bosch-germany/scan    # scan one, no API key needed
curl -F "file=@terms.pdf" "http://127.0.0.1:8000/scan-clauses?max_payment_days=45"
```

*Publicly published OEM purchasing terms for technical demonstration only — zero proprietary data. No affiliation with the companies named.*

## Problem

Procurement teams review vendor contracts for a small set of terms that drive cost and supply risk: payment terms, delivery lead time, and the value of what is being bought. Checking these by hand is slow, and it gets skipped when volume is high. A language model can read the contract, but it should not be the one deciding whether a contract passes policy. Its answers are not reproducible, and nobody can audit them.

## Solution

The service splits the job in two:

1. **Extraction.** A language model (Gemini) turns contract text into a strict Pydantic schema. It does nothing else.
2. **Decision.** Plain Python rules compare the extracted values against configurable policy limits and return a pass/fail report with a reason for every failure.

The model's output is also cross-checked against itself: if the line items don't add up to the stated contract value, the report flags it for human review instead of trusting either number.

## Architecture

```
PDF upload
    |
    v
api.py            validate size and file signature, map errors to HTTP status codes
    |
    v
extraction.py     read text layer in memory (PyMuPDF) -> LLM with response schema
    |                                                    -> ContractExtraction (validated)
    v
policy.py         deterministic rules -> violations (fail)
                  consistency checks  -> warnings (review)
    |
    v
ComplianceReport (JSON)
```

| Module | Responsibility |
|---|---|
| `schemas.py` | Data contracts shared by every layer. Field descriptions double as extraction instructions. |
| `extraction.py` | PDF text extraction and the model call. Raises `DocumentError` or `ExtractionError`, never HTTP errors. |
| `policy.py` | Policy rules and data-quality checks. Pure functions, no I/O. |
| `config.py` | Settings read from environment variables, including policy limits. |
| `api.py` | HTTP layer only. Wires settings and the extractor through FastAPI dependencies. |
| `scanner.py` | Rule-based clause scanner with page and section citations. No model. |
| `presets.py` | Loads the public OEM presets: local copy, download cache or publisher URL, checked against the manifest. |
| `app.py` | Streamlit demo. Uses the same extraction, scanner and policy modules as the API. |

## Tech stack

| Choice | Why |
|---|---|
| FastAPI | Typed request and response models, automatic OpenAPI docs, and dependency injection that lets tests swap out the model client. |
| Pydantic v2 | One schema serves as the model's response format, the validator for its output, and the API contract. |
| PyMuPDF | Fast, reliable text extraction that works on in-memory bytes, so uploads never touch disk. |
| Gemini 2.5 Flash | Supports a JSON response schema natively, which removes free-text parsing. Temperature 0 for repeatable output. |
| pytest, ruff, mypy (strict) | Tests run without an API key or network. CI runs lint, type checks and tests on every push. |

## Key technical decisions

- **The model extracts, the code decides.** Compliance never depends on how the model phrases something. Changing a limit is a config change, not a prompt change.
- **Extractor behind a protocol.** `api.py` depends on a `ContractExtractor` interface. Tests inject a fake, and switching providers means writing one class.
- **Uploads stay in memory.** Earlier versions wrote the upload to disk using the client-supplied filename, which allowed path traversal. Reading bytes directly removes the temp file, the cleanup code and the vulnerability.
- **Specific error codes.** 413 for oversized files, 415 for non-PDFs, 422 for image-only or encrypted PDFs, 502 when the model call fails, 503 when the server has no API key. Upstream error details are logged, not returned to the client.
- **Warnings separate from violations.** A value mismatch doesn't mean the contract breaks policy. It means a person should look. Keeping the two apart stops false failures.

## Running locally

Requires Python 3.11 or newer.

```bash
git clone https://github.com/insan-sll/autonomous-contract-auditor.git
cd autonomous-contract-auditor
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env               # then set GEMINI_API_KEY
```

Start the API. The `--env-file` flag loads your `.env`:

```bash
uvicorn contract_auditor.api:app --reload --env-file .env
```

Audit the bundled sample contract. It has Net 45 terms and a 35-day lead time, so it should fail both rules:

```bash
curl -F "file=@data/sample_contract.pdf" http://127.0.0.1:8000/audit-contract
```

Interactive API docs are at http://127.0.0.1:8000/docs.

### Streamlit demo

A browser front end for both modes. The top section scans a real public OEM preset (Bosch by default) or your own PDF in one click, without an API key. The section below it runs the LLM audit: upload a contract or use the bundled sample, then adjust the policy limits in the sidebar. The model reads the contract once, and changing a limit re-audits instantly without another model call. Without `GEMINI_API_KEY` only the LLM section is disabled.

```bash
export GEMINI_API_KEY=your-key     # or put it in .env and export it
streamlit run app.py
```

To host it on Streamlit Community Cloud, set the main file to `app.py` and add `GEMINI_API_KEY` under the app's secrets. The deployment installs only `requirements.txt`, which is a smaller set than the API needs.

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | none | Required to call the model. |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model used for extraction. |
| `MAX_UPLOAD_MB` | `10` | Upload size limit. |
| `POLICY_MAX_PAYMENT_TERMS_DAYS` | `30` | Longest acceptable payment terms. |
| `POLICY_MAX_LEAD_TIME_DAYS` | `21` | Longest acceptable delivery lead time. |

## Testing

```bash
pytest           # unit and API tests; no API key or network needed
ruff check .     # lint
mypy             # strict type check
```

The tests cover the policy rules, the data-quality checks, PDF parsing edge cases (corrupt, image-only), every HTTP error path, path-traversal filenames, the clause scanner (citations, two-column pages, deviation versus review), and the preset loader (local copy, cache, blocked site, changed checksum).

Two kinds of test data:

- **Synthetic fixtures** for the LLM path: `data/sample_contract.pdf`, made by `scripts/generate_sample_contract.py`, and PDFs generated inside the tests. CI uses only these.
- **Real public presets** for the scanner: after `python scripts/fetch_oem_presets.py`, `tests/test_scanner.py` also checks the scanner against the downloaded OEM PDFs. Without the files these four tests are skipped.

## Limitations

- Scanned contracts without a text layer are rejected; there is no OCR step.
- Amounts are assumed to be in USD.
- Extraction quality depends on the model. The consistency check catches some extraction errors, but not all of them.
- The clause scanner's rules were written against the five presets. On other terms they can miss a clause (reported as `not_stated`) but do not guess values.
