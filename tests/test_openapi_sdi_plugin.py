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
SANDBOX_ID = "openapi_sdi_sandbox"


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(plugin_manager.registry, "is_enabled", lambda plugin_id, session=None: True)
    monkeypatch.setitem(plugin_manager._enabled_cache, PLUGIN_ID, True)


def test_plugin_is_an_einvoice_transmitter_provider():
    plugin = plugin_manager.get_plugin(PLUGIN_ID)
    assert plugin is not None, "copy the plugin into ZenShop/app/plugins/openapi_sdi first"
    assert isinstance(plugin, PluginEInvoiceTransmitterProvider)
    assert plugin.get_einvoice_transmitter({}) is None  # not configured


ADMIN_PASSWORD = "Admin-confirmation-1!"


def _save_settings(admin: TestClient, values: dict):
    """Changing a plugin secret needs the administrator's current password: give the test admin a known one."""
    from app.core.security.passwords import hash_password
    from app.db.models import UserORM
    from app.db.session import SessionLocal

    with SessionLocal() as session:
        session.query(UserORM).filter_by(email="admin@zenshop.com").one().password = hash_password(ADMIN_PASSWORD, rounds=4)
        session.commit()
    return admin.put(f"{API}/plugins/{PLUGIN_ID}/settings", json={"values": values, "current_password": ADMIN_PASSWORD})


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
    assert fiscal_id_of("rssmra80a01h501u") == "RSSMRA80A01H501U"  # a personal fiscal code is kept whole
    assert fiscal_id_of("ITLMRA80A01H501U") == "ITLMRA80A01H501U"  # even when it starts with IT


def test_token_is_encrypted_at_rest_and_masked(enabled, db_session):
    from app.db.models import StoreSettingsORM

    admin = TestClient(app, headers=ADMIN_HEADERS)
    res = _save_settings(admin, {TOKEN_KEY: "tok-123456", SANDBOX_KEY: True})
    assert res.status_code == 200, res.text
    assert res.json()["values"][TOKEN_KEY] != "tok-123456"

    db_session.expire_all()
    stored = db_session.query(StoreSettingsORM).first().extra_settings[TOKEN_KEY]
    assert stored and "tok-123456" not in str(stored)

    read = admin.get(f"{API}/plugins/{PLUGIN_ID}/settings").json()
    assert read["values"][TOKEN_KEY] != "tok-123456"
    assert {f["key"] for f in read["fields"]} == {TOKEN_KEY, SANDBOX_KEY, FISCAL_ID_KEY}

    from app.core.collaborators import einvoice_transmitters_for
    assert [t.transmitter_id for t in einvoice_transmitters_for(db_session)] == [SANDBOX_ID]  # offered once configured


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
    assert _save_settings(admin, {TOKEN_KEY: "tok-test", SANDBOX_KEY: True, FISCAL_ID_KEY: ""}).status_code == 200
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


# ---- B1: sending -------------------------------------------------------------------------------------
from app.plugins.openapi_sdi.transmitter import IntermediaryError, OpenapiSdiTransmitter  # noqa: E402
from app.services.einvoicing.interfaces import EInvoiceDeliveryUnknownError, EInvoiceDocument, is_test_transmitter  # noqa: E402
from tests.test_einvoicing import SELLER, _invoice, customer, product  # noqa: E402,F401  (fixtures)

XML = b'<?xml version="1.0" encoding="UTF-8"?><p:FatturaElettronica versione="FPR12"/>'
DOCUMENT = EInvoiceDocument(filename="IT00743110157_00001.xml", content=XML, format_id="FPR12")
INVOICE_UUID = "cb1e9d7b-a7f5-49f4-8abb-9111467891fd"


def _transmitter(handler, sandbox=True):
    calls = []

    def record(request):
        calls.append(request)
        return handler(request)

    config = OpenapiSdiConfig(token="tok-test", sandbox=sandbox, fiscal_id="00743110157")
    return OpenapiSdiTransmitter(config, OpenapiSdiClient(config, transport=httpx.MockTransport(record))), calls


def test_send_posts_the_raw_xml_and_keeps_the_uuid():
    transmitter, calls = _transmitter(lambda r: httpx.Response(200, json={"success": True, "data": {"uuid": INVOICE_UUID}}))
    assert transmitter.send(DOCUMENT).transmission_id == INVOICE_UUID
    (request,) = calls
    assert request.method == "POST" and str(request.url) == f"{SANDBOX_URL}/invoices"
    assert request.headers["Content-Type"] == "application/xml" and request.content == XML
    assert request.headers["Authorization"] == "Bearer tok-test"


def test_production_sends_to_the_production_host():
    transmitter, calls = _transmitter(lambda r: httpx.Response(200, json={"success": True, "data": {"uuid": "u"}}), sandbox=False)
    transmitter.send(DOCUMENT)
    assert str(calls[0].url) == f"{PRODUCTION_URL}/invoices"
    assert transmitter.display_name == "Openapi SDI" and transmitter.transmitter_id == PLUGIN_ID
    assert not is_test_transmitter(transmitter)
    sandbox = _transmitter(lambda r: httpx.Response(200))[0]
    assert sandbox.transmitter_id == SANDBOX_ID and is_test_transmitter(sandbox)


@pytest.mark.parametrize("status_code, body, expected", [
    (422, {"success": False, "message": "Parsing error: malformed XML", "error": "802"}, "malformed XML"),
    (400, {"success": False, "message": "codice_destinatario: This value should not be blank.", "error": 230}, "codice_destinatario"),
    (402, {"success": False, "message": "Insufficient Credit in Wallet", "error": 611}, "credit"),
    (401, {"success": False, "message": "Unauthorized"}, "access token"),
])
def test_send_failures_are_clear_errors(status_code, body, expected):
    transmitter, _ = _transmitter(lambda r: httpx.Response(status_code, json=body))
    with pytest.raises(IntermediaryError) as err:
        transmitter.send(DOCUMENT)
    assert expected in str(err.value)
    assert err.value.status_code == 502


@pytest.mark.parametrize("status_code, body", [(200, {"success": True, "data": {}}), (504, {})])
def test_an_answer_without_a_verdict_leaves_the_outcome_unknown(status_code, body):
    transmitter, _ = _transmitter(lambda r: httpx.Response(status_code, json=body))
    with pytest.raises(EInvoiceDeliveryUnknownError, match="may have received"):
        transmitter.send(DOCUMENT)


def _raising(error):
    def handler(request):
        raise error("boom", request=request)

    return handler


@pytest.mark.parametrize("error, unknown", [
    (httpx.ReadTimeout, True), (httpx.RemoteProtocolError, True), (httpx.ConnectError, False), (httpx.ConnectTimeout, False),
])
def test_a_lost_answer_asks_to_check_before_sending_again(error, unknown):
    transmitter, _ = _transmitter(_raising(error))
    with pytest.raises(EInvoiceDeliveryUnknownError if unknown else IntermediaryError) as err:
        transmitter.send(DOCUMENT)
    assert ("may have received" in str(err.value)) is unknown
    assert (DOCUMENT.filename in str(err.value)) is unknown


@pytest.fixture
def openapi_transmitter(monkeypatch):
    """The core sends through the Openapi transmitters, whose answers come from ``state.handler``."""
    import app.core.collaborators as collaborators

    class State:
        handler = staticmethod(lambda r: httpx.Response(200, json={"success": True, "data": {"uuid": INVOICE_UUID}}))

    sandbox, calls = _transmitter(lambda r: State.handler(r))
    production, _ = _transmitter(lambda r: State.handler(r), sandbox=False)
    State.calls = calls
    monkeypatch.setattr(collaborators, "einvoice_transmitters_for", lambda session: [sandbox, production])
    return State


@pytest.fixture
def seller():
    admin = TestClient(app, headers=ADMIN_HEADERS)
    res = admin.put(f"{API}/settings", json={
        "store_name": "ZenShop", "tax_settings": {"store_vat_number": "00743110157"},
        "einvoice_settings": {**SELLER, "transmitter": SANDBOX_ID},
    })
    assert res.status_code == 200, res.text
    return admin


def test_core_sends_the_invoice_through_openapi(openapi_transmitter, seller, customer, product):
    invoice = _invoice(seller, customer, product)
    res = seller.post(f"{API}/invoices/{invoice['id']}/einvoice/send")
    assert res.status_code == 200, res.text
    [transmission] = res.json()
    assert transmission["transmitter"] == SANDBOX_ID and transmission["transmission_id"] == INVOICE_UUID
    assert transmission["status"] == "sent"
    assert b"<FatturaElettronicaHeader>" in openapi_transmitter.calls[-1].content  # the XML ZenShop built


def test_a_refused_invoice_is_not_recorded_as_sent(openapi_transmitter, seller, customer, product):
    openapi_transmitter.handler = staticmethod(lambda r: httpx.Response(422, json={"success": False, "message": "Parsing error", "error": "802"}))
    invoice = _invoice(seller, customer, product)
    res = seller.post(f"{API}/invoices/{invoice['id']}/einvoice/send")
    assert res.status_code == 502 and "Parsing error" in res.text
    [attempt] = seller.get(f"{API}/invoices/{invoice['id']}/einvoice/transmissions").json()
    assert attempt["status"] == "not_sent" and attempt["transmission_id"] is None
    assert seller.get(f"{API}/invoices/{invoice['id']}").json()["status"] != "sent"

    openapi_transmitter.handler = staticmethod(lambda r: httpx.Response(200, json={"success": True, "data": {"uuid": INVOICE_UUID}}))
    res = seller.post(f"{API}/invoices/{invoice['id']}/einvoice/send")
    assert res.status_code == 200, res.text  # a refused file can be sent again
    first, second = res.json()
    assert second["status"] == "sent" and second["filename"] != first["filename"]


def _document(seller_xml: str) -> EInvoiceDocument:
    xml = (
        '<p:FatturaElettronica xmlns:p="urn:x" versione="FPR12"><FatturaElettronicaHeader><CedentePrestatore>'
        f"<DatiAnagrafici>{seller_xml}</DatiAnagrafici></CedentePrestatore></FatturaElettronicaHeader></p:FatturaElettronica>"
    )
    return EInvoiceDocument(filename="IT00743110157_00001.xml", content=xml.encode(), format_id="FPR12")


@pytest.mark.parametrize("seller_xml", [
    "<IdFiscaleIVA><IdPaese>IT</IdPaese><IdCodice>00743110157</IdCodice></IdFiscaleIVA>",
    "<IdFiscaleIVA><IdPaese>IT</IdPaese><IdCodice>12345678901</IdCodice></IdFiscaleIVA><CodiceFiscale>00743110157</CodiceFiscale>",
])
def test_the_configured_seller_is_sent(seller_xml):
    transmitter, calls = _transmitter(lambda r: httpx.Response(200, json={"success": True, "data": {"uuid": "u"}}))
    assert transmitter.send(_document(seller_xml)).transmission_id == "u" and len(calls) == 1


def test_another_seller_is_refused_before_calling_openapi():
    transmitter, calls = _transmitter(lambda r: httpx.Response(200, json={"success": True, "data": {"uuid": "u"}}))
    with pytest.raises(IntermediaryError, match="12345678901"):
        transmitter.send(_document("<IdFiscaleIVA><IdPaese>IT</IdPaese><IdCodice>12345678901</IdCodice></IdFiscaleIVA>"))
    assert calls == []


def test_core_records_a_seller_mismatch_as_not_sent(monkeypatch, seller, customer, product):
    import app.core.collaborators as collaborators

    calls = []
    config = OpenapiSdiConfig(token="tok-test", sandbox=True, fiscal_id="12345678901")  # not the store's seller
    other = OpenapiSdiTransmitter(config, OpenapiSdiClient(config, transport=httpx.MockTransport(calls.append)))
    monkeypatch.setattr(collaborators, "einvoice_transmitters_for", lambda session: [other])
    invoice = _invoice(seller, customer, product)
    url = f"{API}/invoices/{invoice['id']}"
    res = seller.post(f"{url}/einvoice/send")
    assert res.status_code == 502 and "00743110157" in res.text, res.text
    [attempt] = seller.get(f"{url}/einvoice/transmissions").json()
    assert attempt["status"] == "not_sent" and calls == []


@pytest.mark.parametrize("format_id", ["EN16931-ES", "FPA12"])
def test_other_formats_are_refused_before_calling_openapi(format_id):
    transmitter, calls = _transmitter(lambda r: httpx.Response(200, json={"success": True, "data": {"uuid": "u"}}))
    document = EInvoiceDocument(filename="x.xml", content=b"<Invoice/>", format_id=format_id)
    with pytest.raises(IntermediaryError, match=format_id):
        transmitter.send(document)
    assert calls == []


def _use(admin, transmitter_id):
    res = admin.put(f"{API}/settings", json={"store_name": "ZenShop", "einvoice_settings": {**SELLER, "transmitter": transmitter_id}})
    assert res.status_code == 200, res.text


def test_a_sandbox_sending_does_not_block_the_real_one(openapi_transmitter, seller, customer, product):
    invoice = _invoice(seller, customer, product)
    url = f"{API}/invoices/{invoice['id']}"
    res = seller.post(f"{url}/einvoice/send")
    assert res.status_code == 200 and res.json()[0]["is_test"] is True, res.text
    assert seller.get(url).json()["status"] != "sent"

    _use(seller, PLUGIN_ID)
    openapi_transmitter.handler = staticmethod(lambda r: httpx.Response(200, json={"success": True, "data": {"uuid": "uuid-real"}}))
    res = seller.post(f"{url}/einvoice/send")
    assert res.status_code == 200, res.text
    assert seller.get(url).json()["status"] == "sent"


def test_a_lost_answer_is_recorded_until_confirmed(openapi_transmitter, seller, customer, product):
    _use(seller, PLUGIN_ID)
    openapi_transmitter.handler = staticmethod(_raising(httpx.ReadTimeout))
    invoice = _invoice(seller, customer, product)
    url = f"{API}/invoices/{invoice['id']}/einvoice"
    res = seller.post(f"{url}/send")
    assert res.status_code == 200, res.text
    [row] = res.json()
    assert row["status"] == "uncertain" and row["filename"] in row["message"]
    assert seller.post(f"{url}/send").status_code != 200  # blocked until someone checks on Openapi

    res = seller.post(f"{url}/transmissions/{row['id']}/outcome", json={"received": True, "transmission_id": "uuid-found"})
    assert res.status_code == 200, res.text
    assert res.json()[0]["status"] == "sent" and res.json()[0]["transmission_id"] == "uuid-found"


# ---- B2: receipts ------------------------------------------------------------------------------------
from app.plugins.openapi_sdi.notifications import receipt_of, sdi_errors  # noqa: E402


def _notification(kind, created_at="2026-11-29T14:13:57+01:00", **message):
    return {"uuid": f"n-{kind}", "invoice_uuid": INVOICE_UUID, "created_at": created_at, "type": kind, "message": message}


def _answer(*notifications):
    return httpx.Response(200, json={"data": list(notifications)})


def test_rejection_carries_every_sdi_error():
    one = {"lista_errori": {"Errore": {"Codice": "00305", "Descrizione": "IdFiscaleIVA del cessionario non valido"}}}
    many = {"lista_errori": {"Errore": [{"Codice": "00200", "Descrizione": "File non conforme"}, {"Codice": "00400"}]}}
    assert sdi_errors(one) == ["00305 - IdFiscaleIVA del cessionario non valido"]
    assert sdi_errors(many) == ["00200 - File non conforme", "00400"]
    assert sdi_errors({}) == [] and sdi_errors(None) == []


def test_notification_becomes_a_receipt_in_naive_utc():
    receipt = receipt_of(_notification("NS", note="Scartata", **{"lista_errori": {"Errore": {"Codice": "00305", "Descrizione": "x"}}}), "t1")
    assert receipt.kind == "NS" and receipt.transmission_id == "t1"
    assert receipt.received_at.isoformat() == "2026-11-29T13:13:57"  # +01:00 -> UTC, no tzinfo
    assert receipt.message == "00305 - x" and receipt.errors == ["00305 - x"]
    assert receipt_of(_notification("RC", note="Consegnata"), "t1").message == "Consegnata"
    assert receipt_of({"type": "RC"}, "t1") is None  # no date
    assert receipt_of({"created_at": "2026-11-29T10:00:00Z"}, "t1") is None  # no type


def test_fetch_receipts_reads_each_awaiting_file():
    answers = {"u1": _answer(_notification("RC")), "u2": _answer(), "u3": httpx.Response(404, json={"success": False, "error": 230})}
    transmitter, calls = _transmitter(lambda r: answers[r.url.path.rsplit("/", 1)[-1]])
    receipts = transmitter.fetch_receipts(["u1", "u2", "u3"])
    assert [(r.transmission_id, r.kind) for r in receipts] == [("u1", "RC")]
    assert [c.url.path for c in calls] == ["/invoices_notifications/u1", "/invoices_notifications/u2", "/invoices_notifications/u3"]


def test_fetch_receipts_stops_when_the_token_is_refused():
    transmitter, calls = _transmitter(lambda r: httpx.Response(401, json={"success": False, "message": "Unauthorized"}))
    with pytest.raises(IntermediaryError, match="access token"):
        transmitter.fetch_receipts(["u1", "u2"])
    assert len(calls) == 1


def _by_file(answers):
    def handler(request):
        answer = answers[request.url.path.rsplit("/", 1)[-1]]
        if isinstance(answer, type):
            raise answer("boom", request=request)
        return answer

    return handler


def test_a_timeout_on_one_file_does_not_block_the_others():
    transmitter, calls = _transmitter(_by_file({"u1": httpx.ReadTimeout, "u2": _answer(_notification("RC"))}))
    assert [r.transmission_id for r in transmitter.fetch_receipts(["u1", "u2"])] == ["u2"]
    assert len(calls) == 2


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.Response(401, json={"success": False})])
def test_receipts_already_read_survive_a_later_stop(failure):
    transmitter, calls = _transmitter(_by_file({"u1": _answer(_notification("RC")), "u2": failure, "u3": _answer()}))
    assert [r.transmission_id for r in transmitter.fetch_receipts(["u1", "u2", "u3"])] == ["u1"]
    assert len(calls) == 2


@pytest.mark.parametrize("files, asked", [(1, 1), (5, 3)])
def test_no_answer_at_all_is_an_error(files, asked):
    transmitter, calls = _transmitter(_raising(httpx.ReadTimeout))
    with pytest.raises(IntermediaryError, match="not reachable"):
        transmitter.fetch_receipts([f"u{n}" for n in range(files)])
    assert len(calls) == asked


def test_core_applies_delivery_and_rejection(openapi_transmitter, seller, customer, product):
    delivered, rejected = _invoice(seller, customer, product), _invoice(seller, customer, product)
    uuids = iter(["uuid-delivered", "uuid-rejected"])
    openapi_transmitter.handler = staticmethod(lambda r: httpx.Response(200, json={"success": True, "data": {"uuid": next(uuids)}}))
    for invoice in (delivered, rejected):
        assert seller.post(f"{API}/invoices/{invoice['id']}/einvoice/send").status_code == 200

    rejection = {"lista_errori": {"Errore": {"Codice": "00305", "Descrizione": "IdFiscaleIVA del cessionario non valido"}}}
    notifications = {
        "uuid-delivered": _answer(_notification("RC", note="Consegnata")),
        "uuid-rejected": _answer(_notification("NS", **rejection)),
    }
    openapi_transmitter.handler = staticmethod(lambda r: notifications.get(r.url.path.rsplit("/", 1)[-1], _answer()))
    assert seller.post(f"{API}/einvoicing/receipts/fetch").json()["applied"] >= 2

    [ok] = seller.get(f"{API}/invoices/{delivered['id']}/einvoice/transmissions").json()
    assert ok["status"] == "delivered" and [r["kind"] for r in ok["receipts"]] == ["RC"]
    [ko] = seller.get(f"{API}/invoices/{rejected['id']}/einvoice/transmissions").json()
    assert ko["status"] == "rejected" and "00305" in ko["message"]

    asked = len(openapi_transmitter.calls)
    seller.post(f"{API}/einvoicing/receipts/fetch")
    paths = [c.url.path for c in openapi_transmitter.calls[asked:]]
    assert "/invoices_notifications/uuid-delivered" not in paths and "/invoices_notifications/uuid-rejected" not in paths


def test_identifiers_stay_one_url_path_segment():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path.decode())
        return httpx.Response(404, json={"success": False})

    client = OpenapiSdiClient(
        OpenapiSdiConfig(token="t", sandbox=True, fiscal_id="x"), transport=httpx.MockTransport(handler),
    )
    assert client.get_business_registry("../invoices?x=1") is None
    assert seen == ["/business_registry_configurations/..%2Finvoices%3Fx%3D1"]


# ---- C: Germany, France, Belgium (Invoice API) -------------------------------------------------------
EU = {"DE": ("DE136695976", "10115"), "FR": ("FR40303265045", "75001"), "BE": ("BE0403170602", "1000")}


@pytest.fixture
def eu_store(monkeypatch, customer, product):  # noqa: F811
    """A store seated in ``country`` selling to a domestic business; Openapi answers from ``state.handler``."""
    import app.core.collaborators as collaborators
    from app.db.models import SalesInvoiceORM
    from app.core.security.crypto import encrypt_field
    from app.db.session import SessionLocal

    class State:
        calls = []
        handler = staticmethod(lambda r: httpx.Response(200, json={"success": True, "data": {"id": "inv-1"}}))

    def record(request):
        State.calls.append(request)
        return State.handler(request)

    def open_store(country, business=True):
        vat, postcode = EU[country]
        config = OpenapiSdiConfig(token="t", sandbox=True, fiscal_id="x", country=country)
        transmitter = OpenapiSdiTransmitter(config, OpenapiSdiClient(config, transport=httpx.MockTransport(record)))
        monkeypatch.setattr(collaborators, "einvoice_transmitters_for", lambda session: [transmitter])
        admin = TestClient(app, headers=ADMIN_HEADERS)
        res = admin.put(f"{API}/settings", json={
            "store_name": "Shop", "tax_settings": {"base_country": country, "store_vat_number": vat},
            "einvoice_settings": {**SELLER, "postcode": postcode, "province": "", "siren": "303265045", "transmitter": SANDBOX_ID},
        })
        assert res.status_code == 200, res.text
        invoice = _invoice(admin, customer, product)
        with SessionLocal() as session:  # a domestic business buyer (issued invoices are immutable through the ORM)
            session.query(SalesInvoiceORM).filter_by(id=invoice["id"]).update({
                "buyer_country": country, "buyer_vat_country": country, "buyer_postal_code": postcode, "buyer_city": "Town",
                "buyer_address": encrypt_field("Main street 1"), "buyer_vat_number": encrypt_field(vat) if business else None,
            }, synchronize_session=False)
            session.commit()
        return admin, f"{API}/invoices/{invoice['id']}/einvoice"

    State.open = staticmethod(open_store)
    return State


@pytest.mark.parametrize("country", ["DE", "FR", "BE"])
def test_eu_invoice_is_sent_as_json_and_followed(eu_store, country):
    admin, url = eu_store.open(country)
    res = admin.post(f"{url}/send")
    assert res.status_code == 200, res.text
    assert res.json()[0]["transmission_id"] == f"{country}:inv-1" and res.json()[0]["status"] == "sent", res.text
    request = eu_store.calls[-1]
    assert str(request.url) == f"https://test.invoice.openapi.com/{country}-invoices"
    body = _json.loads(request.content)
    assert "enc:" not in request.content.decode() and "buyer_reference" not in body and body["type"] == "380"
    assert body["recipient"]["address"]["city"] == "Town" and body["attachments"][0]["mime_type"] == "application/pdf"
    assert round(sum(line["total_net_amount"] for line in body["invoice_lines"]), 2) == body["total_amount_excluding_tax"]
    assert round(body["total_amount_excluding_tax"] + body["total_tax_amount"], 2) == body["total_amount_including_tax"]
    identifier = {"DE": ("vat_number", "DE136695976"), "FR": ("fiscal_id", "303265045"), "BE": ("enterprise_number", "0403170602")}[country]
    assert body["sender"][identifier[0]] == identifier[1]

    eu_store.handler = staticmethod(lambda r: httpx.Response(200, json={"success": True, "data": {
        "updated_at": "2026-12-05 10:00:00", "details": {"external_status": "succeeded"}}}))
    assert admin.post(f"{API}/einvoicing/receipts/fetch").status_code == 200
    assert eu_store.calls[-1].url.path == f"/{country}-invoices/inv-1"
    assert admin.get(f"{url}/transmissions").json()[0]["status"] == "delivered"


def test_eu_private_customer_is_refused_before_calling_openapi(eu_store):
    admin, url = eu_store.open("DE", business=False)
    calls = len(eu_store.calls)
    res = admin.post(f"{url}/send")
    assert res.status_code == 502 and "business customers" in res.text, res.text
    assert len(eu_store.calls) == calls


@pytest.mark.parametrize("status, kind", [("submitted", None), ("under_query", None), ("rejected", "NS"), ("paid", "DT")])
def test_eu_status_becomes_a_receipt(status, kind):
    from app.plugins.openapi_sdi.notifications import receipt_of_status

    receipt = receipt_of_status({"updated_at": "2026-12-05 10:00:00", "details": {"external_status": status}}, "DE:1")
    assert (receipt.kind if receipt else None) == kind


@pytest.mark.parametrize("country, vat, expected", [("DE", "DE 136695976", "DE136695976"), ("BE", "BE 0403.170.602", "0403170602"), ("FR", "FR40303265045", "303265045")])
def test_eu_company_is_registered_on_the_invoice_api(country, vat, expected):
    from app.plugins.openapi_sdi.invoice_api import OpenapiInvoiceClient
    from app.plugins.openapi_sdi.registration import RegistrationService

    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"success": True, "data": {"fiscal_id": expected, "active": True}})

    store = {TOKEN_KEY: "t", "tax": {"base_country": country, "store_vat_number": vat},
             "einvoicing": {"street": "Main 1", "postcode": "1000", "city": "Town"}}
    service = RegistrationService(store, client_for=lambda c: OpenapiInvoiceClient(c, transport=httpx.MockTransport(handler)))
    assert service.register("Shop", "a@example.com").active
    assert str(calls[0].url) == f"https://test.invoice.openapi.com/{country}-configurations"
    body = _json.loads(calls[0].content)
    assert body["fiscal_id"] == expected and body["address"]["country"] == country and body["supplier_invoice"] is False
