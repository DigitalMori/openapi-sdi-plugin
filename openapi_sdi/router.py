"""HTTP adapter of the plugin (``/api/v1/plugins/openapi_sdi``): registration status and registration.

Thin layer: reads the decrypted store settings, calls ``RegistrationService``, maps errors to HTTP.
"""

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.i18n import _
from app.core.permissions import require_permission
from app.core.security import decrypt_sensitive_dict
from app.services.store_settings import IStoreSettingsProvider, get_store_settings_provider

from .client import EMAIL_TAKEN, FISCAL_ID_ALREADY_YOURS, FISCAL_ID_TAKEN_ELSEWHERE, BusinessRegistry, OpenapiSdiError
from .registration import RegistrationNotPossible, RegistrationService, registration_defaults

PERMISSION = "settings:manage"

router = APIRouter(prefix="/openapi_sdi", tags=["Plugin: Openapi SDI"])


class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    email: str = Field(..., min_length=3, max_length=255)


class StoreContext:
    def __init__(self, provider: IStoreSettingsProvider = Depends(get_store_settings_provider)):
        store = provider.get_or_create_settings()
        self.settings: Dict[str, Any] = decrypt_sensitive_dict(dict(getattr(store, "extra_settings", None) or {}))
        self.store_name: str = getattr(store, "store_name", None) or ""
        self.contact_email: str = getattr(store, "contact_email", None) or ""


def get_registration_service(store: StoreContext = Depends()) -> RegistrationService:
    return RegistrationService(store.settings)


def _registry_view(registry: Optional[BusinessRegistry]) -> Optional[Dict[str, Any]]:
    if registry is None:
        return None
    return {
        "fiscal_id": registry.fiscal_id, "name": registry.name, "email": registry.email, "active": registry.active,
        "apply_signature": registry.apply_signature, "apply_legal_storage": registry.apply_legal_storage,
    }


def _openapi_error(exc: OpenapiSdiError) -> HTTPException:
    messages = {
        FISCAL_ID_TAKEN_ELSEWHERE: _("This VAT number is already registered by another Openapi account."),
        FISCAL_ID_ALREADY_YOURS: _("This VAT number is already registered on your Openapi account."),
        EMAIL_TAKEN: _("This email address is already used by another Openapi configuration."),
    }
    if exc.status == 401 or exc.status == 403:
        detail = _("Openapi refused the access token: check it and its SDI scopes.")
    elif exc.status is None:
        detail = _("Openapi is not reachable. Try again in a few minutes.")
    else:
        detail = messages.get(exc.code) or _("Openapi answered: {message}").format(message=exc.message)
    code = status.HTTP_409_CONFLICT if exc.status == 409 else status.HTTP_502_BAD_GATEWAY
    return HTTPException(status_code=code, detail=detail)


def _not_possible(exc: RegistrationNotPossible) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=_(str(exc)))


@router.get("/status", dependencies=[Depends(require_permission(PERMISSION))])
def registration_status(store: StoreContext = Depends(), service: RegistrationService = Depends(get_registration_service)):
    """The VAT number's configuration on Openapi, plus the defaults of the registration form."""
    try:
        current = service.status()
    except OpenapiSdiError as exc:
        raise _openapi_error(exc) from exc
    defaults = registration_defaults(store.settings, store.store_name, store.contact_email)
    return {
        "configured": current.configured, "sandbox": current.sandbox, "fiscal_id": current.fiscal_id,
        "registered": current.registry is not None, "registry": _registry_view(current.registry),
        "defaults": {"name": defaults.name, "email": defaults.email},
    }


@router.post("/register", dependencies=[Depends(require_permission(PERMISSION))])
def register(payload: RegisterRequest, service: RegistrationService = Depends(get_registration_service)):
    """Register the store's VAT number on Openapi (once per VAT number)."""
    try:
        registry = service.register(payload.name, payload.email)
    except RegistrationNotPossible as exc:
        raise _not_possible(exc) from exc
    except OpenapiSdiError as exc:
        raise _openapi_error(exc) from exc
    return {"registered": True, "registry": _registry_view(registry)}
