"""Registration of the store's VAT number on Openapi (SRP: use cases only, no HTTP framework, no database).

Openapi sends and receives invoices only for a ``fiscal_id`` registered on the account
(``/business_registry_configurations``): this is a one-time setup done from the plugin page.
"""

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from app.core.i18n import N_

from .client import BusinessRegistry, OpenapiSdiClient
from .config import OpenapiSdiConfig

_EINVOICE_SETTINGS_KEY = "einvoicing"  # ZenShop core: app.services.einvoicing.settings.SETTINGS_KEY


class RegistrationNotPossible(ValueError):
    """The plugin lacks what the registration needs (token, VAT number, name, email); the message is an msgid."""


@dataclass(frozen=True)
class RegistrationStatus:
    configured: bool  # a token is set
    sandbox: bool
    fiscal_id: str
    registry: Optional[BusinessRegistry]  # None: not registered (or not configured)


@dataclass(frozen=True)
class RegistrationDefaults:
    """What the registration form starts with, from the store settings."""

    name: str
    email: str


def registration_defaults(settings: Mapping[str, Any], store_name: str = "", contact_email: str = "") -> RegistrationDefaults:
    einvoice = settings.get(_EINVOICE_SETTINGS_KEY)
    legal_name = einvoice.get("legal_name") if isinstance(einvoice, Mapping) else ""
    return RegistrationDefaults(name=str(legal_name or store_name or ""), email=str(contact_email or ""))


ClientFactory = Callable[[OpenapiSdiConfig], OpenapiSdiClient]


class RegistrationService:
    def __init__(self, settings: Mapping[str, Any], client_for: ClientFactory = OpenapiSdiClient):
        self._config = OpenapiSdiConfig.from_settings(settings)
        self._client_for = client_for

    def _require_config(self) -> OpenapiSdiConfig:
        if self._config is None:
            raise RegistrationNotPossible(N_("Set the Openapi access token in the plugin settings first."))
        if not self._config.fiscal_id:
            raise RegistrationNotPossible(N_("Set the store VAT number (tax settings) or the VAT number on Openapi first."))
        return self._config

    def status(self) -> RegistrationStatus:
        """Where the store's VAT number stands on Openapi (one GET when configured, none otherwise)."""
        if self._config is None or not self._config.fiscal_id:
            fiscal_id = self._config.fiscal_id if self._config else ""
            return RegistrationStatus(configured=self._config is not None, sandbox=bool(self._config and self._config.sandbox), fiscal_id=fiscal_id, registry=None)
        registry = self._client_for(self._config).get_business_registry(self._config.fiscal_id)
        return RegistrationStatus(configured=True, sandbox=self._config.sandbox, fiscal_id=self._config.fiscal_id, registry=registry)

    def register(self, name: str, email: str) -> BusinessRegistry:
        config = self._require_config()
        name, email = (name or "").strip(), (email or "").strip()
        if not name or "@" not in email:
            raise RegistrationNotPossible(N_("Enter the company name and a valid email address."))
        return self._client_for(config).register_business(config.fiscal_id, name[:255], email[:255])
