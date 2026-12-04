"""Deterministic procurement policy checks.

The language model only extracts data. Every pass/fail decision is made here,
in plain Python, so the outcome is reproducible and easy to audit.
"""

from __future__ import annotations

from dataclasses import dataclass

from contract_auditor.schemas import (
    ClauseCheck,
    ClausePolicyLimits,
    ClauseScan,
    ComplianceReport,
    ContractExtraction,
    PolicyLimits,
    Violation,
)


@dataclass(frozen=True)
class CompliancePolicy:
    max_payment_terms_days: int = 30
    max_lead_time_days: int = 21
    value_tolerance_usd: float = 0.01

    def limits(self) -> PolicyLimits:
        return PolicyLimits(
            max_payment_terms_days=self.max_payment_terms_days,
            max_lead_time_days=self.max_lead_time_days,
            value_tolerance_usd=self.value_tolerance_usd,
        )


def find_violations(extraction: ContractExtraction, policy: CompliancePolicy) -> list[Violation]:
    violations: list[Violation] = []

    if extraction.payment_terms_days > policy.max_payment_terms_days:
        violations.append(
            Violation(
                rule="payment_terms",
                message=(
                    f"Payment terms of {extraction.payment_terms_days} days exceed the "
                    f"maximum of {policy.max_payment_terms_days} days."
                ),
            )
        )

    if extraction.lead_time_days > policy.max_lead_time_days:
        violations.append(
            Violation(
                rule="lead_time",
                message=(
                    f"Lead time of {extraction.lead_time_days} days exceeds the "
                    f"maximum of {policy.max_lead_time_days} days."
                ),
            )
        )

    return violations


def find_data_quality_warnings(
    extraction: ContractExtraction, policy: CompliancePolicy
) -> list[str]:
    """Cross-check extracted figures against each other.

    A mismatch usually means the contract has unlisted charges (freight, tax)
    or the extraction misread a number; either way a person should look.
    """
    warnings: list[str] = []

    if not extraction.line_items:
        warnings.append("No line items were extracted; the contract value cannot be verified.")
        return warnings

    line_sum = round(sum(item.line_total_usd for item in extraction.line_items), 2)
    difference = round(extraction.total_contract_value_usd - line_sum, 2)
    if abs(difference) > policy.value_tolerance_usd:
        warnings.append(
            f"Line items sum to ${line_sum:,.2f} but the stated contract value is "
            f"${extraction.total_contract_value_usd:,.2f} (difference ${difference:,.2f})."
        )

    return warnings


def audit(extraction: ContractExtraction, policy: CompliancePolicy) -> ComplianceReport:
    violations = find_violations(extraction, policy)
    return ComplianceReport(
        extraction=extraction,
        is_compliant=not violations,
        violations=violations,
        warnings=find_data_quality_warnings(extraction, policy),
        policy=policy.limits(),
    )


# ---- Checks for the rule-based clause scan -----------------------------------------------


@dataclass(frozen=True)
class ClausePolicy:
    """Example supplier-side policy for published purchasing terms."""

    max_payment_days: int = 30
    max_warranty_months: int = 24
    accepted_incoterms: tuple[str, ...] = ("EXW", "FCA")

    def limits(self) -> ClausePolicyLimits:
        return ClausePolicyLimits(
            max_payment_days=self.max_payment_days,
            max_warranty_months=self.max_warranty_months,
            accepted_incoterms=list(self.accepted_incoterms),
        )


def check_clauses(scan: ClauseScan, policy: ClausePolicy) -> list[ClauseCheck]:
    """One check per field. A field the document leaves to another contract is "review",
    not a deviation; a field the rules did not find is "not_stated"."""
    checks: list[ClauseCheck] = []

    pay = scan.payment_days
    if pay is None:
        checks.append(
            ClauseCheck(field="payment_days", status="not_stated", detail="No payment term found")
        )
    elif pay.value is None:
        checks.append(
            ClauseCheck(
                field="payment_days", status="review", detail=f"Payment period: {pay.basis}"
            )
        )
    elif pay.value > policy.max_payment_days:
        checks.append(
            ClauseCheck(
                field="payment_days",
                status="deviation",
                detail=f"Net {pay.value} vs policy Net {policy.max_payment_days}",
            )
        )
    else:
        checks.append(ClauseCheck(field="payment_days", status="ok", detail=f"Net {pay.value}"))

    war = scan.warranty
    if war is None:
        checks.append(
            ClauseCheck(field="warranty", status="not_stated", detail="No warranty period found")
        )
    elif war.value is None:
        checks.append(
            ClauseCheck(field="warranty", status="review", detail=f"Warranty: {war.basis}")
        )
    elif war.value > policy.max_warranty_months:
        cap = "up to " if war.basis.startswith("upper limit") else ""
        checks.append(
            ClauseCheck(
                field="warranty",
                status="deviation",
                detail=f"{cap}{war.value} months vs policy {policy.max_warranty_months}",
            )
        )
    else:
        checks.append(ClauseCheck(field="warranty", status="ok", detail=f"{war.value} months"))

    inc = scan.incoterm_default
    if inc is None or inc.code is None:
        checks.append(
            ClauseCheck(
                field="incoterm_default", status="not_stated", detail="No default Incoterm found"
            )
        )
    elif inc.code not in policy.accepted_incoterms:
        checks.append(
            ClauseCheck(
                field="incoterm_default",
                status="deviation",
                detail=f"{inc.code} vs accepted {', '.join(policy.accepted_incoterms)}",
            )
        )
    else:
        checks.append(ClauseCheck(field="incoterm_default", status="ok", detail=inc.code))

    return checks
