"""HTTP client of the Openapi.it SDI API (SRP: transport and error mapping only, no ZenShop state).

Every call sends ``Authorization: Bearer <token>``. Openapi answers ``{"success", "message", "error", "data"}``;
a failure becomes ``OpenapiSdiError`` with the HTTP status, Openapi's error code and its message.
Tests inject an ``httpx.MockTransport``: no network, no real credentials.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

from .config import OpenapiSdiConfig

TIMEOUT_SECONDS = 20.0

# Transport failures raised before the request leaves: Openapi certainly did not receive it.
_NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ProxyError, httpx.UnsupportedProtocol)

# Openapi error codes worth a specific message in the back office.
FISCAL_ID_TAKEN_ELSEWHERE = 615  # the VAT number is registered by another Openapi account
FISCAL_ID_ALREADY_YOURS = 614
EMAIL_TAKEN = 612


class OpenapiSdiError(Exception):
    def __init__(self, message: str, status: Optional[int] = None, code: Optional[int] = None, delivery_unknown: bool = False):
        super().__init__(message)
        self.delivery_unknown = delivery_unknown  # the request may have been carried out despite the failure
        self.message = message
        self.status = status
        self.code = code


@dataclass(frozen=True)
class BusinessRegistry:
    """A VAT number configured on Openapi (``BusinessRegistryConfiguration``)."""

    fiscal_id: str
    name: str
    email: str
    active: bool
    apply_signature: bool
    apply_legal_storage: bool

    @classmethod
    def from_api(cls, data: Dict[str, Any]) -> "BusinessRegistry":
        return cls(
            fiscal_id=str(data.get("fiscal_id") or ""), name=str(data.get("name") or ""),
            email=str(data.get("email") or ""), active=bool(data.get("active")),
            apply_signature=bool(data.get("apply_signature")), apply_legal_storage=bool(data.get("apply_legal_storage")),
        )


def _code(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _segment(value: str) -> str:
    """``value`` as exactly one URL path segment."""
    return quote(value, safe="")


class OpenapiSdiClient:
    def __init__(self, config: OpenapiSdiConfig, transport: Optional[httpx.BaseTransport] = None):
        self._config = config
        self.transport = transport

    @property
    def base_url(self) -> str:
        return self._config.base_url

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        """The ``data`` of a successful answer; raises ``OpenapiSdiError`` otherwise."""
        headers = {"Authorization": f"Bearer {self._config.token}", "Accept": "application/json", **kwargs.pop("headers", {})}
        try:
            with httpx.Client(base_url=self.base_url, timeout=TIMEOUT_SECONDS, transport=self.transport) as http:
                response = http.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise OpenapiSdiError(
                f"Openapi is not reachable: {exc.__class__.__name__}", delivery_unknown=not isinstance(exc, _NEVER_SENT),
            ) from exc
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {}
        if response.is_success and body.get("success") is not False:
            return body.get("data")
        message = str(body.get("message") or f"Openapi answered HTTP {response.status_code}")
        raise OpenapiSdiError(
            message, status=response.status_code, code=_code(body.get("error")), delivery_unknown=response.status_code >= 500,
        )

    # ---- business registry (one-time setup of the store's VAT number) -----------------------------
    def get_business_registry(self, fiscal_id: str) -> Optional[BusinessRegistry]:
        """The configuration of ``fiscal_id``, or ``None`` when it is not registered."""
        try:
            data = self._request("GET", f"/business_registry_configurations/{_segment(fiscal_id)}")
        except OpenapiSdiError as exc:
            if exc.status == 404:
                return None
            raise
        return BusinessRegistry.from_api(data or {})

    def register_business(self, fiscal_id: str, name: str, email: str, legal_storage: bool = False) -> BusinessRegistry:
        """Register ``fiscal_id`` (no digital signature: FatturaPA B2B/B2C does not need it; legal storage is paid)."""
        payload = {
            "fiscal_id": fiscal_id, "name": name, "email": email,
            "apply_signature": False, "apply_legal_storage": legal_storage,
        }
        return BusinessRegistry.from_api(self._request("POST", "/business_registry_configurations", json=payload) or {})

    # ---- invoices ---------------------------------------------------------------------------------
    def send_invoice(self, xml: bytes) -> str:
        """Send a FatturaPA built by ZenShop (raw XML, no signature, no legal storage); returns Openapi's uuid."""
        data = self._request("POST", "/invoices", content=xml, headers={"Content-Type": "application/xml"})
        uuid = str((data or {}).get("uuid") or "") if isinstance(data, dict) else ""
        if not uuid:
            raise OpenapiSdiError("Openapi accepted the invoice without returning its uuid.", status=200, delivery_unknown=True)
        return uuid

    def get_notifications(self, invoice_uuid: str) -> List[Dict[str, Any]]:
        """The SdI notifications of a sent invoice (JSON form), oldest first as Openapi lists them."""
        data = self._request("GET", f"/invoices_notifications/{_segment(invoice_uuid)}")
        return [item for item in (data or []) if isinstance(item, dict)] if isinstance(data, list) else []
