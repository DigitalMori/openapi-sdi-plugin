"""The EN 16931 UBL document ZenShop builds, read back as plain data (SRP: pure XML reading, no network).

The Invoice API takes JSON only. ``xml`` is ZenShop's own validated output, not outside input.
"""

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from decimal import Decimal
from typing import List, Optional

_NS = {
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}


@dataclass(frozen=True)
class Party:
    name: str
    street: str
    city: str
    zip_code: str
    country: str
    vat: str
    registration: str
    email: str


@dataclass(frozen=True)
class Line:
    description: str
    quantity: Decimal
    net: Decimal
    rate: Decimal
    category: str


@dataclass(frozen=True)
class Subtotal:
    taxable: Decimal
    tax: Decimal
    rate: Decimal
    category: str
    reason: str


@dataclass(frozen=True)
class UblInvoice:
    number: str
    issue_date: str
    currency: str
    credit_note: bool
    billing_reference: Optional[dict]
    seller: Party
    buyer: Party
    net: Decimal
    tax: Decimal
    gross: Decimal
    lines: List[Line]
    subtotals: List[Subtotal]


def _text(node: ET.Element, path: str) -> str:
    return (node.findtext(path, default="", namespaces=_NS) or "").strip()


def _amount(node: ET.Element, path: str) -> Decimal:
    return Decimal(_text(node, path) or "0")


def _party(root: ET.Element, role: str) -> Party:
    node = root.find(f"cac:{role}/cac:Party", _NS)
    if node is None:
        raise ValueError(f"The document has no {role}.")
    value = lambda path: _text(node, path)  # noqa: E731
    street = value("cac:PostalAddress/cbc:StreetName")
    city = value("cac:PostalAddress/cbc:CityName")
    return Party(
        name=value("cac:PartyLegalEntity/cbc:RegistrationName"), street="" if street == "-" else street,
        city="" if city == "-" else city, zip_code=value("cac:PostalAddress/cbc:PostalZone"),
        country=value("cac:PostalAddress/cac:Country/cbc:IdentificationCode"),
        vat=value("cac:PartyTaxScheme/cbc:CompanyID").replace(" ", "").upper(),
        registration=value("cac:PartyLegalEntity/cbc:CompanyID"), email=value("cac:Contact/cbc:ElectronicMail"),
    )


def read_ubl(xml: bytes) -> UblInvoice:
    """Raises ``ValueError`` when ``xml`` is not a readable UBL invoice or credit note."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError(str(exc)) from exc
    credit = root.tag.endswith("}CreditNote")
    line_tag, quantity_tag = ("CreditNoteLine", "CreditedQuantity") if credit else ("InvoiceLine", "InvoicedQuantity")
    reference = root.find("cac:BillingReference/cac:InvoiceDocumentReference", _NS)
    return UblInvoice(
        number=_text(root, "cbc:ID"), issue_date=_text(root, "cbc:IssueDate"),
        currency=_text(root, "cbc:DocumentCurrencyCode") or "EUR", credit_note=credit,
        billing_reference=None if reference is None else {
            "document_number": _text(reference, "cbc:ID"), "issue_date": _text(reference, "cbc:IssueDate"),
        },
        seller=_party(root, "AccountingSupplierParty"), buyer=_party(root, "AccountingCustomerParty"),
        net=_amount(root, "cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount"),
        tax=_amount(root, "cac:TaxTotal/cbc:TaxAmount"),
        gross=_amount(root, "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount"),
        lines=[
            Line(
                description=_text(line, "cac:Item/cbc:Name"), quantity=_amount(line, f"cbc:{quantity_tag}"),
                net=_amount(line, "cbc:LineExtensionAmount"),
                rate=_amount(line, "cac:Item/cac:ClassifiedTaxCategory/cbc:Percent"),
                category=_text(line, "cac:Item/cac:ClassifiedTaxCategory/cbc:ID"),
            )
            for line in root.findall(f"cac:{line_tag}", _NS)
        ],
        subtotals=[
            Subtotal(
                taxable=_amount(sub, "cbc:TaxableAmount"), tax=_amount(sub, "cbc:TaxAmount"),
                rate=_amount(sub, "cac:TaxCategory/cbc:Percent"), category=_text(sub, "cac:TaxCategory/cbc:ID"),
                reason=_text(sub, "cac:TaxCategory/cbc:TaxExemptionReason"),
            )
            for sub in root.findall("cac:TaxTotal/cac:TaxSubtotal", _NS)
        ],
    )
