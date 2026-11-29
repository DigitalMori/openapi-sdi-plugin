"""The ZenShop e-invoice transmitter of Openapi (``IEInvoiceTransmitter``).

``send`` posts the validated FatturaPA and keeps Openapi's uuid as the transmission id; the receipts
arrive with step B2. Openapi failures become ``EInvoiceSendError`` with a translated message, so the core
rolls the sending back (the progressive is not consumed) and the back office shows why.
"""

from typing import List, Sequence

from app.core.exceptions import BusinessRuleViolationError
from app.core.i18n import _
from app.services.einvoicing.interfaces import EInvoiceDocument, EInvoiceReceipt, TransmissionResult

from .client import OpenapiSdiClient, OpenapiSdiError
from .config import OpenapiSdiConfig
from .errors import user_message

TRANSMITTER_ID = "openapi_sdi"


class EInvoiceSendError(BusinessRuleViolationError):
    """Openapi did not take the document (the message is already translated)."""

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
            raise EInvoiceSendError(user_message(exc)) from exc
        return TransmissionResult(transmission_id=uuid)

    def fetch_receipts(self, transmission_ids: Sequence[str]) -> List[EInvoiceReceipt]:
        """Step B2: no receipts yet (the files stay "sent")."""
        return []
