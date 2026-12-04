"""Data contracts shared by the extraction layer, the policy engine and the API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class LineItem(BaseModel):
    description: str = Field(description="Name or description of the purchased item or service")
    quantity: int = Field(ge=0, description="Total quantity ordered")
    unit_price_usd: float = Field(ge=0, description="Price per individual unit in USD")

    @property
    def line_total_usd(self) -> float:
        return self.quantity * self.unit_price_usd


class ContractExtraction(BaseModel):
    """Fields extracted from a vendor contract.

    The field descriptions are sent to the model as part of the response schema,
    so they double as extraction instructions.
    """

    vendor_name: str = Field(description="Legal name of the vendor supplying the contract")
    payment_terms_days: int = Field(
        ge=0,
        description=(
            "Net payment terms as an integer ('Net 30' becomes 30, 'Due upon receipt' becomes 0)"
        ),
    )
    lead_time_days: int = Field(
        ge=0,
        description="Delivery lead time in days. If stated in weeks, multiply by 7.",
    )
    total_contract_value_usd: float = Field(
        ge=0, description="Total financial value of the contract in USD"
    )
    line_items: list[LineItem] = Field(description="Every specific item or service being purchased")


class Violation(BaseModel):
    rule: str = Field(description="Machine-readable identifier of the rule that failed")
    message: str


class PolicyLimits(BaseModel):
    max_payment_terms_days: int
    max_lead_time_days: int
    value_tolerance_usd: float


class ComplianceReport(BaseModel):
    extraction: ContractExtraction
    is_compliant: bool
    violations: list[Violation]
    warnings: list[str] = Field(
        description="Data-quality findings that do not fail compliance but need human review"
    )
    policy: PolicyLimits


# ---- Rule-based clause scan (no model) -------------------------------------------------


class ClauseCitation(BaseModel):
    page: int = Field(description="1-based PDF page")
    section: str = Field(description="Numbered section heading the clause sits under")
    quote: str = Field(description="Short excerpt around the matched words")


class Finding(BaseModel):
    value: int | None = Field(default=None, description="Number found, in `unit`")
    unit: str | None = None
    percent: float | None = None
    code: str | None = Field(default=None, description="Incoterm code, such as FCA")
    basis: str = Field(default="stated", description="How the value is set in the document")
    citation: ClauseCitation


class ClauseScan(BaseModel):
    pages: int
    payment_days: Finding | None = None
    early_payment_discount: Finding | None = None
    warranty: Finding | None = None
    incoterm_default: Finding | None = None
    spare_parts_years: Finding | None = None


class ClauseCheck(BaseModel):
    field: str
    status: Literal["ok", "deviation", "review", "not_stated"]
    detail: str


class ClausePolicyLimits(BaseModel):
    max_payment_days: int
    max_warranty_months: int
    accepted_incoterms: list[str]


class ClauseScanReport(BaseModel):
    source: str
    scan: ClauseScan
    checks: list[ClauseCheck]
    policy: ClausePolicyLimits
    runtime_ms: float
