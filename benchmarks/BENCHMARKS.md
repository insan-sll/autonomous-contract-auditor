# Benchmarks on real public data

Every number on this page comes from running the scripts in `scripts/` on public documents. Nothing is simulated. Rules only: no language model is used in these runs, so the same input gives the same output.

Corpora retrieved 2026-12-04. Python 3.13.18; pypdf 6.17.0, pdfplumber 0.11.10, requests 2.34.2.

## Reproduce

Run from the folder that contains this file. Public copy, with every script: [insan-sll/autonomous-contract-auditor/benchmarks](https://github.com/insan-sll/autonomous-contract-auditor/tree/main/benchmarks).

```bash
pip install pypdf pdfplumber requests
python scripts/fetch_public_corpora.py   # downloads into data/public_benchmarks/ (git-ignored)
python scripts/parse_oem_aeb.py
python scripts/benchmark_zugferd.py
python scripts/analyze_ted_awards.py
python scripts/export_benchmarks.py     # writes lib/data/realBenchmarks.json and this file
```

## Corpora

| Set | Source | Files |
|---|---|---|
| OEM purchasing terms | Official PDFs from Siemens, Bosch, BMW, Mercedes-Benz, ZEISS | 6 of 6 available (1 saved by hand), 115 pages |
| ZUGFeRD / Factur-X | [ZUGFeRD/corpus](https://github.com/ZUGFeRD/corpus) @ `02d4b56`, valid examples only | 30 hybrid PDFs |
| XRechnung | [itplr-kosit/xrechnung-testsuite](https://github.com/itplr-kosit/xrechnung-testsuite) @ `1ce1daf`, standard business cases | 66 XML |
| EU procurement awards | TED Search API v3, German buyers, contract award notices, CPV 31/34/42 | 100 notices (2026-12-01 to 2026-12-04) |

`bmw_production_ipc_en.pdf` was saved by hand from its official URL, because the site blocks scripted downloads. SHA-256 `1dca9e82ec2f02b8…`.

## 1. OEM purchasing terms → Contract Auditor

Clauses are found with fixed rules on page text, with the page and numbered section kept for every hit. They are then checked against an example supplier policy (`scripts/policy_baseline.json`): payment within 30 days, warranty up to 24 months, default Incoterm in EXW, FCA.

| Document | Pages | Payment | Warranty | Default Incoterm | Parse time |
|---|---|---|---|---|---|
| Siemens: General Conditions of Purchase, status 2025-10-01 | 5 | Net 60 (p.2), 3% if paid in 14 days | 36 months (p.2) | DDP (p.1) | 930 ms |
| Bosch: Terms and Conditions of Purchase (Germany, English) | 5 | Net 30 (p.1) | 36 months (p.2) | FCA (p.1) | 661 ms |
| BMW: International Terms and Conditions for the Purchase of Production Materials (IPC), version 2022-12-01 | 21 | set in supply contract (p.7) | up to 60 months (p.11) | FCA (p.6) | 1538 ms |
| Mercedes-Benz: Mercedes-Benz Special Terms (MBST) 2025 | 75 | not stated | not stated | not stated | 2106 ms |
| Mercedes-Benz: Allgemeine Einkaufsbedingungen, Stand 10/26 | 3 | not stated | statutory (p.1) | not stated | 525 ms |
| ZEISS: Terms & Conditions of Purchase V2.1.1 | 6 | Net 45 (p.1) | 12 months (p.1) | not stated | 921 ms |

Deviations from the example policy: 6. Siemens payment days: Net 60 vs baseline Net 30; Siemens warranty: 36 months vs baseline 24; Siemens incoterm default: DDP vs accepted EXW, FCA; Bosch warranty: 36 months vs baseline 24; BMW warranty: up to 60 months vs baseline 24; ZEISS payment days: Net 45 vs baseline Net 30.

115 pages parsed in 6.7 s total. Notes: the Siemens document is issued by Siemens, S.A. (Spain); its default Incoterm is DDP or DAP depending on where the supplier sits (the citation quotes the condition). BMW's IPC leave the payment period to the supply contract and cap warranty at the sooner of the end-customer warranty or five years. The ZEISS terms are US terms. The Mercedes-Benz Special Terms supplement other contracts, so payment and Incoterm are not stated there; the Mercedes AEB ties warranty to the statutory period.

## 2. E-invoices → Invoice Pipeline

Each hybrid ZUGFeRD / Factur-X PDF holds the invoice twice: as printed text and as an embedded CII XML file. The XML is taken as ground truth. A rule-based extractor reads only the printed text (German, English and French labels) and is scored per field.

| Field | Correct | Accuracy |
|---|---|---|
| `invoice_id` | 29 / 30 | 96.7% |
| `currency` | 30 / 30 | 100.0% |
| `tax_basis_total` | 30 / 30 | 100.0% |
| `tax_total` | 29 / 30 | 96.7% |
| `grand_total` | 30 / 30 | 100.0% |
| **All five fields** | **28 / 30 invoices** | **98.7% of fields** |

Median 37.0 ms per invoice for the visual extraction (p95 47.2 ms). The embedded XML of all 30 of 30 invoices passes the totals check (net + tax = gross, within €0.02).

Misses, kept as they are:

- `Mustangproject__MustangGnuaccountingBeispielRE-20201121_508_withBOM.pdf`, `invoice_id`: XML says `RE-20201121/508`, printed page gives `RE-20190610/507`.
- `intarsys__zugferd_2p0_EN16931_Rechnungskorrektur.pdf`, `tax_total`: XML says `-1.12`, printed page gives `1.12`.

Honest caveat: Label rules were written while looking at these 30 files, so this is not a held-out test. The first rule set scored 89.3% field accuracy (134/150); label gaps found in that run were fixed. Remaining misses are kept, not tuned away.

XRechnung: 66 KoSIT test invoices (33 UBL, 33 CII). 198 of 198 arithmetic checks pass (line sum = line total, line total − allowances + charges = tax basis, tax basis + tax = gross; €0.02 tolerance). Median 0.47 ms per file.

## 3. Public procurement awards → spend analytics (the problem behind Supply Chain SQL Analytics)

The 100 most recent German contract award notices for electrical equipment (CPV 31), transport equipment (34) and industrial machinery (42), published 2026-12-01 to 2026-12-04 (out of 47,424 matching notices on TED). 51 publish an awarded value; 49 do not and are left out of the totals, not estimated.

- Total awarded: €92,412,560; median award €315,713.
- The 10 largest awards hold 83.8% of the value. Buyer concentration (HHI): 1,467 across 82 buyers.
- Largest: €25,000,000, DB Regio AG (Bukr 12) (notice 841705-2026).

| CPV division | Notices | With value | Awarded |
|---|---|---|---|
| 31 Electrical machinery and equipment | 12 | 5 | €3,283,127 |
| 34 Transport equipment | 71 | 33 | €78,893,576 |
| 42 Industrial machinery | 17 | 13 | €10,235,856 |

| Top buyers by awarded value | Share |
|---|---|
| DB Regio AG (Bukr 12) | 27.1% |
| Hamburger Energienetze GmbH | 21.6% |
| Busservice Watzinger GmbH & Co. KG | 9.0% |
| Vestische Straßenbahnen GmbH | 8.3% |
| GfA A.d.ö.R | 8.2% |

A 4-day window is a snapshot, not a market view. Rerun the fetch script for a fresh one.
