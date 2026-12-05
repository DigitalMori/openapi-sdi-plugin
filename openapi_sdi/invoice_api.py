"""HTTP client of the Openapi Invoice API (Germany, France, Belgium): configurations, sending, status.

API: https://console.openapi.com/apis/invoice/documentation . Same token and error shape as the SDI API,
different hosts. It never forwards identifiers unquoted.
"""

from typing import Any, Dict, Optional

from .client import BusinessRegistry, OpenapiSdiClient, OpenapiSdiError, _segment
from .countries import INVOICE_API_COUNTRIES

PRODUCTION_URL = "https://invoice.openapi.com"
SANDBOX_URL = "https://test.invoice.openapi.com"


def _country(code: str) -> str:
    if code not in INVOICE_API_COUNTRIES:
        raise ValueError(f"Country not served by the Invoice API: {code!r}")
    return code


class OpenapiInvoiceClient(OpenapiSdiClient):
    @property
    def base_url(self) -> str:
        return SANDBOX_URL if self._config.sandbox else PRODUCTION_URL

    # ---- company configuration --------------------------------------------------------------------
    def get_business_registry(self, fiscal_id: str) -> Optional[BusinessRegistry]:
        try:
            data = self._request("GET", f"/{_country(self._config.country)}-configurations/{_segment(fiscal_id)}")
        except OpenapiSdiError as exc:
            if exc.status == 404:
                return None
            raise
        return BusinessRegistry.from_api(data or {})

    def register_business(
        self, fiscal_id: str, name: str, email: str, legal_storage: bool = False, address: Optional[Dict[str, str]] = None,
    ) -> BusinessRegistry:
        """Register the company for sending only (receiving invoices is not supported)."""
        country = _country(self._config.country)
        payload = {
            "fiscal_id": fiscal_id, "name": name, "email": email, "address": {**(address or {}), "country": country},
            "customer_invoice": True, "supplier_invoice": False,
        }
        return BusinessRegistry.from_api(self._request("POST", f"/{country}-configurations", json=payload) or {})

    # ---- invoices ---------------------------------------------------------------------------------
    def send_document(self, country: str, payload: Dict[str, Any]) -> str:
        data = self._request("POST", f"/{_country(country)}-invoices", json=payload)
        invoice_id = str((data or {}).get("id") or "") if isinstance(data, dict) else ""
        if not invoice_id:
            raise OpenapiSdiError("Openapi accepted the invoice without returning its id.", status=200, delivery_unknown=True)
        return invoice_id

    def get_document(self, country: str, invoice_id: str) -> Dict[str, Any]:
        data = self._request("GET", f"/{_country(country)}-invoices/{_segment(invoice_id)}")
        return data if isinstance(data, dict) else {}
