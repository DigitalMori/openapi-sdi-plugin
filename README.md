# Openapi SDI (plugin ZenShop)

Invia le fatture elettroniche (FatturaPA) di ZenShop al Sistema di Interscambio (SdI) tramite [Openapi.it](https://console.openapi.com/apis/sdi/documentation) e scarica le ricevute (RC, NS, MC…).

ZenShop genera e valida l'XML; il plugin collega solo l'intermediario (`PluginEInvoiceTransmitterProvider` del core).

> **Stato: 0.1.0, in sviluppo.** Impostazioni, registrazione della partita IVA e invio delle fatture funzionano. Le ricevute non ci sono ancora: le fatture inviate restano "inviate".

## Requisiti

- ZenShop con la fatturazione elettronica (schema FatturaPA 1.2.4) e la firma `fetch_receipts(transmission_ids)` dell'interfaccia `IEInvoiceTransmitter`.
- Un account Openapi.it con credito e un token per l'API SDI.

## Installazione

1. Una sola volta: genera la chiave di firma e dai fiducia alla chiave pubblica.
   ```bash
   cd /percorso/ZenShop
   uv run python manage.py plugins keygen --out ~/.zenshop-keys/plugin_signing_key.pem
   ```
   Aggiungi al `.env` di ZenShop la riga `PLUGIN_PUBLIC_KEY="..."` stampata dal comando. Fuori da `development` serve anche `ALLOW_PLUGIN_UPLOAD=true`.
2. Costruisci lo zip: `python tools/build_zip.py --key ~/.zenshop-keys/plugin_signing_key.pem` (serve `pip install cryptography`). Lo zip firmato va in `dist/openapi_sdi.zip`.
3. In ZenShop vai su **Plugin** > **Carica plugin**, scegli lo zip e abilita **Openapi SDI**.

## Configurazione

1. **Token.** Nella [console Openapi](https://console.openapi.com/oauth) crea un token con gli scope dell'API SDI: `sdi.openapi.it/...` per la produzione, `test.sdi.openapi.it/...` per la sandbox.
2. **Impostazioni del plugin** (**Plugin** > **Openapi SDI** > **Impostazioni**):

   | Campo | Significato |
   |---|---|
   | Token di accesso Openapi | Il token del punto 1. ZenShop lo salva cifrato e lo mostra mascherato. |
   | Sandbox | Acceso di default: usa `test.sdi.openapi.it` e niente arriva al vero SdI. Spegnilo solo per la produzione. |
   | Partita IVA su Openapi | Facoltativa. Vuota: la partita IVA del negozio delle impostazioni fiscali, senza prefisso `IT`. |

3. **Registrazione della partita IVA** (una volta sola). Apri la pagina **Openapi SDI** nella sidebar e premi **Registra la partita IVA**. Ragione sociale ed email sono già compilate con i dati di fatturazione elettronica e l'email del negozio. La partita IVA viene registrata senza firma digitale e senza conservazione a norma, che dal 2027 costa 30 € l'anno per partita IVA.
4. **Intermediario.** In **Impostazioni** > **Fatturazione elettronica** scegli **Openapi SDI** come intermediario.

Sandbox e produzione hanno registrazioni separate: dopo il passaggio in produzione bisogna registrare di nuovo la partita IVA.

### Errori frequenti

| Messaggio | Causa |
|---|---|
| Partita IVA già registrata da un altro account Openapi | Errore 615: la partita IVA è legata a un altro account. Va liberata da lì o tramite il supporto Openapi. |
| Openapi ha rifiutato il token di accesso | Token scaduto, sbagliato o senza gli scope SDI dell'ambiente scelto. |
| Openapi non è raggiungibile | Rete o servizio Openapi momentaneamente non disponibili. |

## API del plugin

Sotto `/api/v1/plugins/openapi_sdi`, permesso `settings:manage`:

- `GET /status`: configurazione, ambiente, partita IVA, registrazione su Openapi e valori iniziali del modulo.
- `POST /register` con `{"name", "email"}`: registra la partita IVA.

## Struttura

| File | Ruolo |
|---|---|
| `openapi_sdi/plugin.py` | Metadati, impostazioni, pagina, menu, router |
| `openapi_sdi/config.py` | Lettura delle impostazioni e base URL (nessuna chiamata di rete) |
| `openapi_sdi/client.py` | Client HTTP Openapi (`httpx`) ed errori |
| `openapi_sdi/registration.py` | Casi d'uso: stato e registrazione della partita IVA |
| `openapi_sdi/router.py` | Adattatore HTTP del plugin |
| `openapi_sdi/transmitter.py` | Intermediario per il core (`IEInvoiceTransmitter`): invio |
| `openapi_sdi/errors.py` | Messaggi degli errori Openapi |
| `openapi_sdi/templates/connection.jinja2` | Pagina del back office |
| `openapi_sdi/locales/it.json` | Traduzioni italiane |

## Test

I test girano dentro un checkout di ZenShop: servono i suoi fixture e il suo database. Le chiamate a Openapi sono simulate con `httpx.MockTransport`, quindi niente rete e nessuna credenziale reale.

1. Copia `openapi_sdi/` in `ZenShop/app/plugins/openapi_sdi` e `tests/test_openapi_sdi_plugin.py` in `ZenShop/tests/`.
2. Da ZenShop: `ENVIRONMENT=development .venv/bin/python -m pytest tests/test_openapi_sdi_plugin.py "tests/test_plugin_catalogs.py::test_plugin_translates_all_its_messages[it-openapi_sdi]"`.
3. Rimuovi le due copie e controlla che in `app/plugins/` non resti `zz_sample`.

## Licenza

AGPL-3.0, vedi `LICENSE`.
