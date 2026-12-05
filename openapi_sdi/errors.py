"""Openapi failures as messages for the back office (SRP: one place, shared by the page API and the sending)."""

from app.core.i18n import _

from .client import EMAIL_TAKEN, FISCAL_ID_ALREADY_YOURS, FISCAL_ID_TAKEN_ELSEWHERE, OpenapiSdiError
from .invoice_payload import BUYER_ADDRESS, BUYER_ID, FOREIGN_BUYER, PDF, REFERENCE, SELLER_ADDRESS, SELLER_ID

INSUFFICIENT_CREDIT_STATUS = 402


def payload_message(reason: str) -> str:
    """Why an invoice cannot be sent through the Invoice API."""
    return {
        SELLER_ID: _("The seller VAT or company number is missing or not valid."),
        SELLER_ADDRESS: _("The seller address is incomplete: street, postcode and city are needed."),
        BUYER_ID: _("Only business customers with a valid VAT number can receive this invoice."),
        BUYER_ADDRESS: _("The customer address is incomplete: street, postcode and city are needed."),
        FOREIGN_BUYER: _("Only customers in the seller country are supported."),
        REFERENCE: _("The credit note does not refer to an invoice."),
        PDF: _("The PDF copy of the invoice is missing: update ZenShop."),
    }.get(reason, _("The electronic invoice cannot be read."))


def unsupported_format_message(format_id: str) -> str:
    """For a document that is not an Italian FatturaPA."""
    return _(
        "Openapi cannot send documents in the {format_id} format: only Italy, Germany, France and Belgium."
    ).format(format_id=format_id)


def seller_mismatch_message(configured: str, found: str) -> str:
    """For an invoice whose seller is not the VAT number the plugin works with."""
    return _(
        "The invoice seller ({found}) is not the VAT number set for Openapi ({configured}): "
        "check the plugin settings and the tax settings."
    ).format(found=found, configured=configured)


def unknown_delivery_message(filename: str) -> str:
    """For a sending whose outcome is unknown: someone has to look it up on Openapi and confirm it."""
    return _(
        "Openapi may have received {filename} even though no confirmation arrived. "
        "Check the invoices in the Openapi console, then confirm the outcome on the Invoices page."
    ).format(filename=filename)


def user_message(exc: OpenapiSdiError) -> str:
    """The translated message of an Openapi failure (Openapi's own text when nothing more specific applies)."""
    if exc.status is None:
        return _("Openapi is not reachable. Try again in a few minutes.")
    if exc.status in (401, 403):
        return _("Openapi refused the access token: check it and its SDI scopes.")
    if exc.status == INSUFFICIENT_CREDIT_STATUS:
        return _("Not enough credit on Openapi: top up the account and try again.")
    by_code = {
        FISCAL_ID_TAKEN_ELSEWHERE: _("This VAT number is already registered by another Openapi account."),
        FISCAL_ID_ALREADY_YOURS: _("This VAT number is already registered on your Openapi account."),
        EMAIL_TAKEN: _("This email address is already used by another Openapi configuration."),
    }
    if exc.code in by_code:
        return by_code[exc.code]
    if exc.status in (400, 422):
        return _("Openapi refused the request: {message}").format(message=exc.message)
    return _("Openapi answered: {message}").format(message=exc.message)
