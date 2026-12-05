"""SdI notifications of Openapi as ZenShop receipts (SRP: pure mapping, no network).

Openapi turns the SdI XML into JSON: ``lista_errori.Errore`` is one object or a list of them. ``created_at``
is ISO 8601 with an offset; ZenShop stores naive UTC datetimes.
"""

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.services.einvoicing.interfaces import EInvoiceReceipt


def _utc(value: Any) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def sdi_errors(message: Any) -> List[str]:
    """``"Codice - Descrizione"`` for every error of a rejection (NS)."""
    if not isinstance(message, dict):
        return []
    listed = message.get("lista_errori")
    errors = listed.get("Errore") if isinstance(listed, dict) else listed
    if isinstance(errors, dict):
        errors = [errors]
    found = []
    for error in errors or []:
        if not isinstance(error, dict):
            continue
        code, text = str(error.get("Codice") or "").strip(), str(error.get("Descrizione") or "").strip()
        if code or text:
            found.append(" - ".join(part for part in (code, text) if part))
    return found


# Invoice API ``external_status`` -> ZenShop receipt kind; the statuses still open are left out.
_STATUS_KINDS = {
    **dict.fromkeys(("succeeded", "acknowledged", "in_process"), "RC"),
    **dict.fromkeys(("accepted", "conditionally_accepted", "partially_paid", "paid"), "DT"),
    **dict.fromkeys(("rejected", "failed", "no_action_taken"), "NS"),
}


def receipt_of_status(document: Dict[str, Any], transmission_id: str) -> Optional[EInvoiceReceipt]:
    """The receipt of an Invoice API document's current status, or ``None`` while it has no outcome."""
    details = document.get("details") if isinstance(document.get("details"), dict) else {}
    status = str(details.get("external_status") or "").strip().lower()
    kind = _STATUS_KINDS.get(status)
    received_at = _utc(document.get("updated_at"))
    if kind is None or received_at is None:
        return None
    return EInvoiceReceipt(transmission_id=transmission_id, kind=kind, received_at=received_at, message=status, errors=[])


def receipt_of(notification: Dict[str, Any], transmission_id: str) -> Optional[EInvoiceReceipt]:
    """The receipt of one Openapi notification, or ``None`` when it lacks its type or date."""
    kind = str(notification.get("type") or "").strip().upper()
    received_at = _utc(notification.get("created_at"))
    if not kind or received_at is None:
        return None
    message = notification.get("message") if isinstance(notification.get("message"), dict) else {}
    errors = sdi_errors(message)
    note = str(message.get("note") or "").strip()
    return EInvoiceReceipt(
        transmission_id=transmission_id, kind=kind, received_at=received_at,
        message="; ".join(errors) or note or None,  # a rejection shows the SdI errors, not the note
        content=json.dumps(message, ensure_ascii=False) if message else None, errors=errors,
    )
