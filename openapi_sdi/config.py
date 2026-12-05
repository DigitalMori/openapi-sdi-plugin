"""Connection settings of the Openapi SDI plugin (SRP): read from the store settings, no network.

Keys live in the store's extra settings. ``openapi_sdi_access_token`` contains ``access_token``, so the
ZenShop core encrypts it at rest and masks it in the admin UI.
"""

import re
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from .countries import INVOICE_API_COUNTRIES, company_id

TOKEN_KEY = "openapi_sdi_access_token"
SANDBOX_KEY = "openapi_sdi_sandbox"
FISCAL_ID_KEY = "openapi_sdi_fiscal_id"

PRODUCTION_URL = "https://sdi.openapi.it"
SANDBOX_URL = "https://test.sdi.openapi.it"

_TAX_SETTINGS_KEY = "tax"  # ZenShop core: app.services.tax.settings.SETTINGS_KEY
# Only before the 11 digits of an Italian VAT number: a personal fiscal code starts with letters too.
_COUNTRY_PREFIX = re.compile(r"^IT(?=[0-9]{11}$)")


def fiscal_id_of(value: Any) -> str:
    """Openapi's ``fiscal_id``: without spaces; a VAT number loses its ``IT`` prefix ("IT 0074..." -> "0074...")."""
    text = re.sub(r"[\s.\-]", "", str(value or "")).upper()
    return _COUNTRY_PREFIX.sub("", text)


def _flag(value: Any, default: bool) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


@dataclass(frozen=True)
class OpenapiSdiConfig:
    token: str
    sandbox: bool
    fiscal_id: str
    country: str = "IT"  # the store's seat: which Openapi API registers the company

    @property
    def base_url(self) -> str:
        return SANDBOX_URL if self.sandbox else PRODUCTION_URL

    @classmethod
    def from_settings(cls, settings: Mapping[str, Any]) -> Optional["OpenapiSdiConfig"]:
        """The configuration, or ``None`` while the token is missing (the plugin then offers no transmitter)."""
        token = str(settings.get(TOKEN_KEY) or "").strip()
        if not token:
            return None
        tax = settings.get(_TAX_SETTINGS_KEY)
        store_vat = tax.get("store_vat_number") if isinstance(tax, Mapping) else None
        base = str((tax.get("base_country") if isinstance(tax, Mapping) else "") or "IT").upper()
        country = base if base in INVOICE_API_COUNTRIES else "IT"
        override = settings.get(FISCAL_ID_KEY)
        if country == "IT":
            fiscal_id = fiscal_id_of(override) or fiscal_id_of(store_vat)
        else:
            einvoice = settings.get("einvoicing")
            einvoice = einvoice if isinstance(einvoice, Mapping) else {}
            registry = (einvoice.get("siret") or einvoice.get("siren")) if country == "FR" else None
            fiscal_id = company_id(country, override or registry or store_vat)
        return cls(token=token, sandbox=_flag(settings.get(SANDBOX_KEY), default=True), fiscal_id=fiscal_id, country=country)
