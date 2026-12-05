"""A UBL invoice as the JSON of ``POST /{DE|FR|BE}-invoices`` (SRP: pure mapping, no network).

Domestic business customers only: public bodies (Leitweg-ID, Chorus Pro) and cross-border sending are not
supported. The document's ``BuyerReference`` is never forwarded: in Germany it would make the invoice B2G.
"""

import base64
from decimal import Decimal
from typing import Any, Dict, Optional

from .countries import company_id
from .ubl import Party, UblInvoice

# UNCL5305 category -> (Openapi's tax_category, VATEX code)
_CATEGORIES = {
    "S": ("standard", None), "AE": ("reverse_charge", "VATEX-EU-AE"), "G": ("export", "VATEX-EU-G"), "E": ("exempt", None),
}


class PayloadError(ValueError):
    """The invoice lacks what the network needs; ``reason`` is one of the constants below."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


SELLER_ID, BUYER_ID, BUYER_ADDRESS, SELLER_ADDRESS, FOREIGN_BUYER, REFERENCE, PDF = (
    "seller_id", "buyer_id", "buyer_address", "seller_address", "foreign_buyer", "reference", "pdf",
)


def _address(party: Party, reason: str) -> Dict[str, str]:
    if not (party.street and party.city and party.zip_code):
        raise PayloadError(reason)
    return {"street_address": party.street[:100], "city": party.city[:60], "zip_code": party.zip_code, "country": party.country}


def _entity(country: str, party: Party, identifier: str, address_reason: str) -> Dict[str, Any]:
    entity: Dict[str, Any] = {"name": party.name, "address": _address(party, address_reason)}
    if country == "DE":
        entity["vat_number"] = identifier
    elif country == "BE":
        entity["enterprise_number"] = identifier
    else:
        entity["fiscal_id"] = identifier
        if party.vat:
            entity["vat_id"] = party.vat
    return entity


def _seller_id(country: str, seller: Party) -> str:
    first = seller.registration if country == "FR" else seller.vat
    return company_id(country, first) or company_id(country, seller.vat)


def seller_id_of(country: str, invoice: UblInvoice) -> str:
    identifier = _seller_id(country, invoice.seller)
    if not identifier:
        raise PayloadError(SELLER_ID)
    return identifier


def build_payload(country: str, invoice: UblInvoice, visual_pdf: Optional[bytes]) -> Dict[str, Any]:
    seller_id = seller_id_of(country, invoice)
    if invoice.buyer.country != country:
        raise PayloadError(FOREIGN_BUYER)
    buyer_id = company_id(country, invoice.buyer.vat)
    if not buyer_id:
        raise PayloadError(BUYER_ID)
    if invoice.credit_note and not invoice.billing_reference:
        raise PayloadError(REFERENCE)
    if country in ("DE", "FR") and not visual_pdf:
        raise PayloadError(PDF)

    sign = Decimal(-1) if invoice.credit_note else Decimal(1)
    money = lambda value: float(sign * abs(value))  # noqa: E731  (credit notes: negative amounts)
    recipient = _entity(country, invoice.buyer, buyer_id, BUYER_ADDRESS)
    if invoice.buyer.email:
        recipient["email"] = invoice.buyer.email
    lines = []
    for line in invoice.lines:
        quantity = abs(line.quantity) or Decimal(1)
        category, _code = _CATEGORIES.get(line.category, ("standard", None))
        lines.append({
            "description": line.description, "quantity": float(quantity),
            "unit_price": float(sign * (abs(line.net) / quantity).quantize(Decimal("0.00000001"))),
            "total_net_amount": money(line.net), "tax_rate": float(line.rate), "tax_category": category,
            "unit_of_measure": "C62",
        })
    subtotals = []
    for sub in invoice.subtotals:
        category, code = _CATEGORIES.get(sub.category, ("standard", None))
        item: Dict[str, Any] = {
            "taxable_amount": money(sub.taxable), "tax_amount": money(sub.tax), "tax_category": category,
            ("vat_rate" if country == "FR" else "tax_rate"): float(sub.rate),
        }
        if sub.rate == 0:
            if sub.reason:
                item["tax_exemption_reason"] = sub.reason
            if code:
                item["tax_exemption_reason_code"] = code
        subtotals.append(item)
    payload: Dict[str, Any] = {
        "document_number": invoice.number, "issue_date": invoice.issue_date, "currency": invoice.currency,
        "type": "381" if invoice.credit_note else "380",
        "total_amount_excluding_tax": money(invoice.net), "total_tax_amount": money(invoice.tax),
        "total_amount_including_tax": money(invoice.gross),
        "sender": _entity(country, invoice.seller, seller_id, SELLER_ADDRESS), "recipient": recipient,
        "invoice_lines": lines, "tax_subtotals": subtotals,
    }
    if invoice.billing_reference:
        payload["billing_reference"] = invoice.billing_reference
    if visual_pdf:
        payload["attachments"] = [{
            "document": base64.b64encode(visual_pdf).decode("ascii"), "mime_type": "application/pdf",
            "filename": f"{invoice.number.replace('/', '-')}.pdf",
        }]
    return payload
