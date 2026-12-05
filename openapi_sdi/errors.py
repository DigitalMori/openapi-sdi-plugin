"""Openapi failures as messages for the back office (SRP: one place, shared by the page API and the sending)."""

from app.core.i18n import _

from .client import EMAIL_TAKEN, FISCAL_ID_ALREADY_YOURS, FISCAL_ID_TAKEN_ELSEWHERE, OpenapiSdiError

INSUFFICIENT_CREDIT_STATUS = 402


def unsupported_format_message(format_id: str) -> str:
    """For a document that is not an Italian FatturaPA."""
    return _(
        "Openapi SDI sends only Italian electronic invoices (FatturaPA): this document is in the {format_id} format."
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
