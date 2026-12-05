"""Openapi.it SDI: sends ZenShop's FatturaPA documents to the Italian exchange system (SdI) and fetches the receipts.

The ZenShop core builds and validates the XML; this plugin only connects the intermediary
(``PluginEInvoiceTransmitterProvider``). API: https://console.openapi.com/apis/sdi/documentation
"""

from typing import Any, Dict, List, Mapping, Optional

from fastapi import APIRouter

from app.core.i18n import N_, _
from app.core.plugin_contracts import BasePlugin

from .config import FISCAL_ID_KEY, SANDBOX_KEY, TOKEN_KEY, OpenapiSdiConfig

PLUGIN_ID = "openapi_sdi"
PAGE_SLUG = "connection"
PERMISSION = "settings:manage"  # the same people who configure the store


class OpenapiSdiPlugin(BasePlugin):
    id = PLUGIN_ID
    name = "Openapi SDI"
    version = "1.1.0"
    description = "Sends electronic invoices to the Italian exchange system (SdI) through Openapi.it."
    author = "ZenShop Core Team"

    def get_extra_settings_schema(self) -> List[Dict[str, Any]]:
        """Labels are translated per request (the core calls this while serving the settings)."""
        return [
            {
                "key": TOKEN_KEY, "type": "text", "default": "",
                "label": _("Openapi access token"),
                "description": _("Token with the SDI scopes, created in the Openapi console. Stored encrypted."),
            },
            {
                "key": SANDBOX_KEY, "type": "boolean", "default": True,
                "label": _("Sandbox"),
                "description": _("Test environment (test.sdi.openapi.it): nothing reaches the real exchange system."),
            },
            {
                "key": FISCAL_ID_KEY, "type": "text", "default": "",
                "label": _("VAT number on Openapi"),
                "description": _("Empty: the store VAT number of the tax settings."),
            },
        ]

    def get_api_router(self) -> Optional[APIRouter]:
        """``/api/v1/plugins/openapi_sdi``: registration status and registration of the VAT number."""
        from .router import router

        return router

    def get_backoffice_pages(self) -> List[Dict[str, Any]]:
        return [{
            "slug": PAGE_SLUG, "template": f"{PLUGIN_ID}/templates/connection.jinja2",
            "permission": PERMISSION, "active_view": PLUGIN_ID,
        }]

    def get_navigation_items(self) -> List[Dict[str, Any]]:
        return [{
            "title": N_("Openapi SDI"), "url": f"/backoffice/plugins/{PLUGIN_ID}/{PAGE_SLUG}",
            "icon": "ti ti-send", "active_view": PLUGIN_ID, "permission": PERMISSION,
        }]

    def get_einvoice_transmitter(self, settings: Mapping[str, Any]) -> Optional[Any]:
        """The Openapi transmitter, or ``None`` while the token is missing (then it is not offered)."""
        from .client import OpenapiSdiClient
        from .transmitter import OpenapiSdiTransmitter

        config = OpenapiSdiConfig.from_settings(settings)
        if config is None:
            return None
        return OpenapiSdiTransmitter(config, OpenapiSdiClient(config))
