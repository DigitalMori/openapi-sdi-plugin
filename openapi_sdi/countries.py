"""The countries of the Openapi Invoice API and their identifiers (SRP: pure rules)."""

import re

INVOICE_API_COUNTRIES = ("DE", "FR", "BE")
FORMAT_PREFIX = "EN16931-"  # ZenShop's format ids: "EN16931-DE", ...


def company_id(country: str, value: str) -> str:
    """Openapi's ``fiscal_id`` from a VAT or company number: DE keeps the prefix, BE and FR use digits.

    FR: a SIRET (14) or SIREN (9); from a VAT number, its last nine digits are the SIREN. Empty when unusable.
    """
    text = re.sub(r"[^A-Z0-9]", "", str(value or "").upper())
    if country == "DE":
        digits = text.removeprefix("DE")
        return f"DE{digits}" if re.fullmatch(r"[0-9]{9}", digits) else ""
    if country == "BE":
        digits = text.removeprefix("BE")
        return digits if re.fullmatch(r"[01][0-9]{9}", digits) else ""
    if re.fullmatch(r"FR[0-9A-Z]{2}[0-9]{9}", text):
        return text[-9:]
    return text if re.fullmatch(r"[0-9]{9}|[0-9]{14}", text) else ""
