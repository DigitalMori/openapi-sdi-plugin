"""Openapi SDI plugin.

Run from a ZenShop checkout (it needs ZenShop's conftest and database fixtures): copy the plugin
folder into ZenShop/app/plugins/openapi_sdi and this file into ZenShop/tests/, run pytest, then
remove both copies.
"""

import json as _json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.plugins import plugin_manager
from app.main import app
from app.services.einvoicing.interfaces import PluginEInvoiceTransmitterProvider
from app.plugins.openapi_sdi.client import FISCAL_ID_TAKEN_ELSEWHERE, OpenapiSdiClient, OpenapiSdiError
from app.plugins.openapi_sdi.config import (
    FISCAL_ID_KEY, PRODUCTION_URL, SANDBOX_KEY, SANDBOX_URL, TOKEN_KEY, OpenapiSdiConfig, fiscal_id_of,
)
from tests.conftest import ADMIN_HEADERS

API = settings.API_V1_STR
PLUGIN_ID = "openapi_sdi"


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(plugin_manager.registry, "is_enabled", lambda plugin_id, session=None: True)
    monkeypatch.setitem(plugin_manager._enabled_cache, PLUGIN_ID, True)


def test_plugin_is_an_einvoice_transmitter_provider():
    plugin = plugin_manager.get_plugin(PLUGIN_ID)
    assert plugin is not None, "copy the plugin into ZenShop/app/plugins/openapi_sdi first"
    assert isinstance(plugin, PluginEInvoiceTransmitterProvider)
    assert plugin.get_einvoice_transmitter({}) is None  # not configured


# ---- A2: settings --------------------------------------------------------------------------------
def test_settings_schema_declares_token_sandbox_and_fiscal_id():
    fields = {f["key"]: f for f in plugin_manager.get_plugin(PLUGIN_ID).get_extra_settings_schema()}
    assert set(fields) == {TOKEN_KEY, SANDBOX_KEY, FISCAL_ID_KEY}
    assert fields[SANDBOX_KEY]["type"] == "boolean" and fields[SANDBOX_KEY]["default"] is True


def test_no_configuration_without_a_token():
    assert OpenapiSdiConfig.from_settings({}) is None
    assert OpenapiSdiConfig.from_settings({TOKEN_KEY: "   "}) is None


def test_sandbox_is_the_default_and_production_is_explicit():
    assert OpenapiSdiConfig.from_settings({TOKEN_KEY: "t"}).base_url == SANDBOX_URL
    assert OpenapiSdiConfig.from_settings({TOKEN_KEY: "t", SANDBOX_KEY: True}).base_url == SANDBOX_URL
    assert OpenapiSdiConfig.from_settings({TOKEN_KEY: "t", SANDBOX_KEY: False}).base_url == PRODUCTION_URL
    assert OpenapiSdiConfig.from_settings({TOKEN_KEY: "t", SANDBOX_KEY: "false"}).base_url == PRODUCTION_URL


def test_fiscal_id_defaults_to_the_store_vat_number_without_country():
    store = {TOKEN_KEY: "t", "tax": {"store_vat_number": "IT 00743110157"}}
    assert OpenapiSdiConfig.from_settings(store).fiscal_id == "00743110157"
    assert OpenapiSdiConfig.from_settings({**store, FISCAL_ID_KEY: "it12345678901"}).fiscal_id == "12345678901"
    assert fiscal_id_of(None) == ""


def test_token_is_encrypted_at_rest_and_masked(enabled, db_session):
    from app.db.models import StoreSettingsORM

    admin = TestClient(app, headers=ADMIN_HEADERS)
    res = admin.put(f"{API}/plugins/{PLUGIN_ID}/settings", json={"values": {TOKEN_KEY: "tok-123456", SANDBOX_KEY: True}})
    assert res.status_code == 200, res.text
    assert res.json()["values"][TOKEN_KEY] != "tok-123456"

    db_session.expire_all()
    stored = db_session.query(StoreSettingsORM).first().extra_settings[TOKEN_KEY]
    assert stored and "tok-123456" not in str(stored)

    read = admin.get(f"{API}/plugins/{PLUGIN_ID}/settings").json()
    assert read["values"][TOKEN_KEY] != "tok-123456"
    assert {f["key"] for f in read["fields"]} == {TOKEN_KEY, SANDBOX_KEY, FISCAL_ID_KEY}

    from app.core.collaborators import einvoice_transmitters_for
    assert einvoice_transmitters_for(db_session) == []  # configured, but no transmitter before step B1


# ---- A3: HTTP client (httpx.MockTransport: no network) ---------------------------------------------
CONFIG = OpenapiSdiConfig(token="tok-test", sandbox=True, fiscal_id="00743110157")
REGISTRY = {
    "id": "x1", "fiscal_id": "00743110157", "name": "ZenShop S.r.l.", "email": "fatture@example.com",
    "apply_signature": False, "apply_legal_storage": False, "active": True,
}


def _client(handler):
    calls = []

    def record(request):
        calls.append(request)
        return handler(request)

    return OpenapiSdiClient(CONFIG, transport=httpx.MockTransport(record)), calls


def test_get_business_registry_sends_the_token_to_the_sandbox():
    client, calls = _client(lambda r: httpx.Response(200, json={"success": True, "data": REGISTRY}))
    registry = client.get_business_registry("00743110157")
    assert registry.active and registry.fiscal_id == "00743110157"
    (request,) = calls
    assert str(request.url) == f"{SANDBOX_URL}/business_registry_configurations/00743110157"
    assert request.headers["Authorization"] == "Bearer tok-test"


def test_unregistered_fiscal_id_is_none():
    client, _ = _client(lambda r: httpx.Response(404, json={"success": False, "message": "Fiscal ID not found", "error": 404}))
    assert client.get_business_registry("00743110157") is None


def test_register_business_without_signature_and_legal_storage():
    client, calls = _client(lambda r: httpx.Response(200, json={"success": True, "data": REGISTRY}))
    registry = client.register_business("00743110157", "ZenShop S.r.l.", "fatture@example.com")
    assert registry.name == "ZenShop S.r.l."
    (request,) = calls
    assert request.method == "POST" and request.url.path == "/business_registry_configurations"
    body = _json.loads(request.content)
    assert body == {
        "fiscal_id": "00743110157", "name": "ZenShop S.r.l.", "email": "fatture@example.com",
        "apply_signature": False, "apply_legal_storage": False,
    }


def test_openapi_errors_carry_status_code_and_message():
    client, _ = _client(lambda r: httpx.Response(409, json={
        "success": False, "message": "This fiscal_id is already registered by another account", "error": 615, "data": None,
    }))
    with pytest.raises(OpenapiSdiError) as err:
        client.register_business("00743110157", "ZenShop", "fatture@example.com")
    assert err.value.status == 409 and err.value.code == FISCAL_ID_TAKEN_ELSEWHERE
    assert "another account" in err.value.message


def test_unreachable_or_non_json_answers_are_errors():
    def down(request):
        raise httpx.ConnectError("boom", request=request)

    client, _ = _client(down)
    with pytest.raises(OpenapiSdiError, match="not reachable"):
        client.get_business_registry("00743110157")

    client, _ = _client(lambda r: httpx.Response(502, text="<html>Bad gateway</html>"))
    with pytest.raises(OpenapiSdiError) as err:
        client.get_business_registry("00743110157")
    assert err.value.status == 502


# ---- A4: back-office page and registration API ---------------------------------------------------
STATUS_URL = f"{API}/plugins/{PLUGIN_ID}/status"
REGISTER_URL = f"{API}/plugins/{PLUGIN_ID}/register"
PAGE_URL = f"/backoffice/plugins/{PLUGIN_ID}/connection"


@pytest.fixture
def openapi(enabled, monkeypatch):
    """Openapi answers from ``openapi.handler`` (no network); the plugin has a token and the store a VAT number."""
    from app.plugins.openapi_sdi import router as plugin_router
    from app.plugins.openapi_sdi.registration import RegistrationService

    class Fake:
        calls = []
        handler = staticmethod(lambda request: httpx.Response(404, json={"success": False, "error": 404}))

    def record(request):
        Fake.calls.append(request)
        return Fake.handler(request)

    def service(store: plugin_router.StoreContext = plugin_router.Depends()):
        return RegistrationService(store.settings, client_for=lambda c: OpenapiSdiClient(c, transport=httpx.MockTransport(record)))

    app.dependency_overrides[plugin_router.get_registration_service] = service
    admin = TestClient(app, headers=ADMIN_HEADERS)
    assert admin.put(f"{API}/plugins/{PLUGIN_ID}/settings", json={"values": {TOKEN_KEY: "tok-test", SANDBOX_KEY: True, FISCAL_ID_KEY: ""}}).status_code == 200
    assert admin.put(f"{API}/settings", json={
        "store_name": "ZenShop", "contact_email": "fatture@example.com", "tax_settings": {"store_vat_number": "IT00743110157"},
    }).status_code == 200
    yield Fake
    app.dependency_overrides.pop(plugin_router.get_registration_service, None)


def test_status_without_token_asks_for_the_configuration(enabled):
    admin = TestClient(app, headers=ADMIN_HEADERS)
    assert admin.put(f"{API}/plugins/{PLUGIN_ID}/settings", json={"values": {TOKEN_KEY: ""}}).status_code == 200
    from app.db.session import SessionLocal
    from app.db.models import StoreSettingsORM

    with SessionLocal() as s:  # an empty value keeps the stored secret: drop it for this test
        row = s.query(StoreSettingsORM).first()
        extra = dict(row.extra_settings or {})
        extra.pop(TOKEN_KEY, None)
        row.extra_settings = extra
        s.commit()
    data = admin.get(STATUS_URL).json()
    assert data["configured"] is False and data["registered"] is False


def test_status_of_an_unregistered_vat_number_offers_the_defaults(openapi):
    data = TestClient(app, headers=ADMIN_HEADERS).get(STATUS_URL).json()
    assert data["configured"] and data["sandbox"] and data["fiscal_id"] == "00743110157"
    assert data["registered"] is False
    assert data["defaults"]["email"] == "fatture@example.com"
    assert str(openapi.calls[-1].url).endswith("/business_registry_configurations/00743110157")


def test_register_then_status_is_active(openapi):
    openapi.handler = staticmethod(lambda r: httpx.Response(200, json={"success": True, "data": REGISTRY}))
    admin = TestClient(app, headers=ADMIN_HEADERS)
    res = admin.post(REGISTER_URL, json={"name": "ZenShop S.r.l.", "email": "fatture@example.com"})
    assert res.status_code == 200, res.text
    assert res.json()["registry"]["active"] is True
    body = _json.loads(openapi.calls[-1].content)
    assert body["fiscal_id"] == "00743110157" and body["apply_signature"] is False
    assert admin.get(STATUS_URL).json()["registered"] is True


def test_vat_number_of_another_account_is_a_clear_conflict(openapi):
    openapi.handler = staticmethod(lambda r: httpx.Response(409, json={"success": False, "message": "taken", "error": 615}))
    res = TestClient(app, headers=ADMIN_HEADERS).post(REGISTER_URL, json={"name": "ZenShop", "email": "fatture@example.com"})
    assert res.status_code == 409
    assert "another Openapi account" in res.text


def test_invalid_email_is_refused_before_calling_openapi(openapi):
    calls = len(openapi.calls)
    res = TestClient(app, headers=ADMIN_HEADERS).post(REGISTER_URL, json={"name": "ZenShop", "email": "nope"})
    assert res.status_code == 422
    assert len(openapi.calls) == calls


def test_customers_cannot_use_the_registration_api(openapi):
    from tests.conftest import CUSTOMER_HEADERS

    customer = TestClient(app, headers=CUSTOMER_HEADERS)
    assert customer.get(STATUS_URL).status_code == 403
    assert customer.post(REGISTER_URL, json={"name": "x", "email": "a@b.c"}).status_code == 403


def test_page_is_served(enabled):
    res = TestClient(app, headers=ADMIN_HEADERS).get(PAGE_URL)
    assert res.status_code == 200, res.text[:300]
    assert 'id="osdiRegisterForm"' in res.text and "/api/v1/plugins/openapi_sdi" in res.text
