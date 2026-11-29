"""The ZenShop e-invoice transmitter of Openapi (``IEInvoiceTransmitter``).

``send`` posts the validated FatturaPA and keeps Openapi's uuid as the transmission id. ``fetch_receipts``
reads the notifications of each file still awaiting an outcome. Openapi failures become
``IntermediaryError`` with a translated message: on sending, the core rolls back (the progressive is not
consumed) and the back office shows why.
"""

import logging
from typing import List, Sequence

from app.core.exceptions import BusinessRuleViolationError
from app.core.i18n import _
from app.services.einvoicing.interfaces import EInvoiceDocument, EInvoiceReceipt, TransmissionResult

from .client import OpenapiSdiClient, OpenapiSdiError
from .config import OpenapiSdiConfig
from .errors import user_message
from .notifications import receipt_of

logger = logging.getLogger(__name__)

TRANSMITTER_ID = "openapi_sdi"


class IntermediaryError(BusinessRuleViolationError):
    """Openapi could not do what was asked (the message is already translated)."""

    status_code = 502


class OpenapiSdiTransmitter:
    transmitter_id = TRANSMITTER_ID

    def __init__(self, config: OpenapiSdiConfig, client: OpenapiSdiClient):
        self._config = config
        self._client = client

    @property
    def display_name(self) -> str:
        return _("Openapi SDI (sandbox)") if self._config.sandbox else _("Openapi SDI")

    def send(self, document: EInvoiceDocument) -> TransmissionResult:
        try:
            uuid = self._client.send_invoice(document.content)
        except OpenapiSdiError as exc:
            raise IntermediaryError(user_message(exc)) from exc
        return TransmissionResult(transmission_id=uuid)

    def fetch_receipts(self, transmission_ids: Sequence[str]) -> List[EInvoiceReceipt]:
        """All the notifications of these files (the core skips those it already has).

        A file Openapi does not know, or a failure on one file, never blocks the others; a failure that would
        hit every file (token refused, Openapi unreachable) stops at once with its message.
        """
        receipts: List[EInvoiceReceipt] = []
        for transmission_id in transmission_ids:
            try:
                notifications = self._client.get_notifications(transmission_id)
            except OpenapiSdiError as exc:
                if exc.status is None or exc.status in (401, 403):
                    raise IntermediaryError(user_message(exc)) from exc
                logger.warning("Openapi SDI notifications of %s: HTTP %s %s", transmission_id, exc.status, exc.message)
                continue
            receipts.extend(r for r in (receipt_of(n, transmission_id) for n in notifications) if r is not None)
        return receipts
