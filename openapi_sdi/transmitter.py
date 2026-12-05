"""The ZenShop e-invoice transmitter of Openapi (``IEInvoiceTransmitter``).

``send`` posts the validated FatturaPA and keeps Openapi's uuid as the transmission id. ``fetch_receipts``
reads the notifications of each file still awaiting an outcome. Openapi failures become
``IntermediaryError`` with a translated message: on sending, the core rolls back (the progressive is not
consumed) and the back office shows why. When Openapi may have received the file anyway, ``send`` raises
``EInvoiceDeliveryUnknownError``: the core records the sending as uncertain until a person confirms it.
"""

import logging
from typing import List, Optional, Sequence

from app.core.exceptions import BusinessRuleViolationError
from app.core.i18n import _
from app.services.einvoicing.interfaces import (
    EInvoiceDeliveryUnknownError, EInvoiceDocument, EInvoiceReceipt, TransmissionResult,
)

from .client import OpenapiSdiClient, OpenapiSdiError
from .config import OpenapiSdiConfig
from .errors import seller_mismatch_message, unknown_delivery_message, unsupported_format_message, user_message
from .notifications import receipt_of
from .seller import seller_fiscal_ids

logger = logging.getLogger(__name__)

TRANSMITTER_ID = "openapi_sdi"
# A different id keeps test files apart: their receipts are never asked to the production host.
SANDBOX_TRANSMITTER_ID = "openapi_sdi_sandbox"
# After this many files in a row without an answer, the others are left to the next run.
MAX_UNANSWERED = 3
# The only format the exchange system gets from this plugin: FatturaPA between private parties.
SUPPORTED_FORMATS = ("FPR12",)


class IntermediaryError(BusinessRuleViolationError):
    """Openapi could not do what was asked (the message is already translated)."""

    status_code = 502


class OpenapiSdiTransmitter:
    def __init__(self, config: OpenapiSdiConfig, client: OpenapiSdiClient):
        self._config = config
        self._client = client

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

    @staticmethod
    def _check_format(document: EInvoiceDocument) -> None:
        """Refuse the documents of other countries (e.g. EN 16931 UBL): nothing leaves."""
        if document.format_id not in SUPPORTED_FORMATS:
            raise IntermediaryError(unsupported_format_message(document.format_id))

    def _check_seller(self, document: EInvoiceDocument) -> None:
        """Refuse a file of a seller other than the configured ``fiscal_id`` (nothing leaves)."""
        configured, found = self._config.fiscal_id, seller_fiscal_ids(document.content)
        if configured and found and configured not in found:
            raise IntermediaryError(seller_mismatch_message(configured, ", ".join(sorted(found))))

    def send(self, document: EInvoiceDocument) -> TransmissionResult:
        self._check_format(document)
        self._check_seller(document)
        try:
            uuid = self._client.send_invoice(document.content)
        except OpenapiSdiError as exc:
            if exc.delivery_unknown:
                logger.error("Openapi SDI: outcome of %s unknown: HTTP %s %s", document.filename, exc.status, exc.message)
                raise EInvoiceDeliveryUnknownError(unknown_delivery_message(document.filename)) from exc
            raise IntermediaryError(user_message(exc)) from exc
        return TransmissionResult(transmission_id=uuid)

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
                notifications = self._client.get_notifications(transmission_id)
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
            receipts.extend(r for r in (receipt_of(n, transmission_id) for n in notifications) if r is not None)
        stopped_by_refusal = failure is not None and (failure.status in (401, 403) or not failure.delivery_unknown)
        if failure is not None and not receipts and (stopped_by_refusal or unanswered >= MAX_UNANSWERED or not answered):
            raise IntermediaryError(user_message(failure)) from failure
        return receipts
