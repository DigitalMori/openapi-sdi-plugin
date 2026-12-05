"""The ZenShop e-invoice transmitter of Openapi (``IEInvoiceTransmitter``): Italy (SDI API), DE/FR/BE (Invoice API).

``send`` posts the validated FatturaPA and keeps Openapi's uuid as the transmission id. ``fetch_receipts``
reads the notifications of each file still awaiting an outcome. Openapi failures become
``IntermediaryError`` with a translated message: on sending, the core rolls back (the progressive is not
consumed) and the back office shows why. When Openapi may have received the file anyway, ``send`` raises
``EInvoiceDeliveryUnknownError``: the core records the sending as uncertain until a person confirms it.
"""

import logging
from typing import Callable, List, Optional, Sequence

from app.core.exceptions import BusinessRuleViolationError
from app.core.i18n import _
from app.services.einvoicing.interfaces import (
    EInvoiceDeliveryUnknownError, EInvoiceDocument, EInvoiceReceipt, TransmissionResult,
)

from .client import OpenapiSdiClient, OpenapiSdiError
from .config import OpenapiSdiConfig
from .countries import FORMAT_PREFIX, INVOICE_API_COUNTRIES
from .errors import (
    payload_message, seller_mismatch_message, unknown_delivery_message, unsupported_format_message, user_message,
)
from .invoice_api import OpenapiInvoiceClient
from .invoice_payload import PayloadError, build_payload
from .notifications import receipt_of, receipt_of_status
from .seller import seller_fiscal_ids
from .ubl import read_ubl

logger = logging.getLogger(__name__)

TRANSMITTER_ID = "openapi_sdi"
# A different id keeps test files apart: their receipts are never asked to the production host.
SANDBOX_TRANSMITTER_ID = "openapi_sdi_sandbox"
# After this many files in a row without an answer, the others are left to the next run.
MAX_UNANSWERED = 3
SDI_FORMAT = "FPR12"  # FatturaPA between private parties, through the SDI API
# EN 16931 documents go through the Invoice API; their transmission ids read "DE:<id>".
INVOICE_API_FORMATS = {f"{FORMAT_PREFIX}{country}": country for country in INVOICE_API_COUNTRIES}


class IntermediaryError(BusinessRuleViolationError):
    """Openapi could not do what was asked (the message is already translated)."""

    status_code = 502


class OpenapiSdiTransmitter:
    def __init__(self, config: OpenapiSdiConfig, client: OpenapiSdiClient, invoices: Optional[OpenapiInvoiceClient] = None):
        self._config = config
        self._client = client
        self._invoices = invoices or OpenapiInvoiceClient(config, transport=client.transport)

    @property
    def transmitter_id(self) -> str:
        return SANDBOX_TRANSMITTER_ID if self._config.sandbox else TRANSMITTER_ID

    @property
    def is_test(self) -> bool:
        """The core's ``SandboxAwareEInvoiceTransmitter``: sandbox sendings never mark an invoice as sent."""
        return self._config.sandbox

    @property
    def display_name(self) -> str:
        return _("Openapi SDI (sandbox)") if self._config.sandbox else _("Openapi SDI")

    def _check_seller(self, document: EInvoiceDocument) -> None:
        """Refuse a file of a seller other than the configured ``fiscal_id`` (nothing leaves)."""
        configured, found = self._config.fiscal_id, seller_fiscal_ids(document.content)
        if configured and found and configured not in found:
            raise IntermediaryError(seller_mismatch_message(configured, ", ".join(sorted(found))))

    def _prepare(self, document: EInvoiceDocument) -> Callable[[], str]:
        """Everything that can fail before anything leaves; returns the call that sends."""
        if document.format_id == SDI_FORMAT:
            self._check_seller(document)
            return lambda: self._client.send_invoice(document.content)
        country = INVOICE_API_FORMATS.get(document.format_id)
        if country is None:
            raise IntermediaryError(unsupported_format_message(document.format_id))
        try:
            payload = build_payload(country, read_ubl(document.content), getattr(document, "visual_pdf", None))
        except PayloadError as exc:
            raise IntermediaryError(payload_message(exc.reason)) from exc
        except (ValueError, ArithmeticError) as exc:
            raise IntermediaryError(payload_message("unreadable")) from exc
        return lambda: f"{country}:{self._invoices.send_document(country, payload)}"

    def send(self, document: EInvoiceDocument) -> TransmissionResult:
        deliver = self._prepare(document)
        try:
            uuid = deliver()
        except OpenapiSdiError as exc:
            if exc.delivery_unknown:
                logger.error("Openapi SDI: outcome of %s unknown: HTTP %s %s", document.filename, exc.status, exc.message)
                raise EInvoiceDeliveryUnknownError(unknown_delivery_message(document.filename)) from exc
            raise IntermediaryError(user_message(exc)) from exc
        return TransmissionResult(transmission_id=uuid)

    def _receipts_of(self, transmission_id: str) -> List[Optional[EInvoiceReceipt]]:
        """The SDI notifications, or the current status of an Invoice API document."""
        country, separator, invoice_id = transmission_id.partition(":")
        if not (separator and country in INVOICE_API_COUNTRIES):
            if self._config.country == "IT":
                return [receipt_of(n, transmission_id) for n in self._client.get_notifications(transmission_id)]
            country, invoice_id = self._config.country, transmission_id  # an id confirmed by hand
        return [receipt_of_status(self._invoices.get_document(country, invoice_id), transmission_id)]

    def fetch_receipts(self, transmission_ids: Sequence[str]) -> List[EInvoiceReceipt]:
        """All the notifications of these files (the core skips those it already has).

        A file Openapi does not know, or a failure on one file, never blocks the others. The run stops when the
        token is refused, Openapi cannot be contacted or ``MAX_UNANSWERED`` files in a row get no answer. The
        receipts already read are returned; a failure is raised only when there are none.
        """
        receipts: List[EInvoiceReceipt] = []
        failure: Optional[OpenapiSdiError] = None
        answered = unanswered = 0
        for transmission_id in transmission_ids:
            try:
                found = self._receipts_of(transmission_id)
            except OpenapiSdiError as exc:
                logger.warning("Openapi SDI notifications of %s: HTTP %s %s", transmission_id, exc.status, exc.message)
                if exc.status in (401, 403) or (exc.status is None and not exc.delivery_unknown):
                    failure = exc
                    break
                if exc.status is not None:
                    answered, unanswered = answered + 1, 0
                    continue
                failure, unanswered = exc, unanswered + 1
                if unanswered >= MAX_UNANSWERED:
                    break
                continue
            answered, unanswered = answered + 1, 0
            receipts.extend(r for r in found if r is not None)
        stopped_by_refusal = failure is not None and (failure.status in (401, 403) or not failure.delivery_unknown)
        if failure is not None and not receipts and (stopped_by_refusal or unanswered >= MAX_UNANSWERED or not answered):
            raise IntermediaryError(user_message(failure)) from failure
        return receipts
