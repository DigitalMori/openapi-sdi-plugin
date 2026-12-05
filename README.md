# Openapi SDI (plugin ZenShop)

Invia le fatture elettroniche (FatturaPA) di ZenShop al Sistema di Interscambio (SdI) tramite [Openapi.it](https://console.openapi.com/apis/sdi/documentation) e scarica le ricevute (RC, NS, MC…).

ZenShop genera e valida l'XML; il plugin collega solo l'intermediario (`PluginEInvoiceTransmitterProvider` del core).

> **Versione 1.2.0.** Impostazioni, registrazione della partita IVA, invio delle fatture e ricevute, provati con risposte HTTP simulate. **Non ancora provato contro la sandbox Openapi**: fallo prima di usarlo in produzione (vedi *Prova in sandbox*).

## Germania, Francia e Belgio

Il paese è quello della sede del negozio (impostazioni fiscali). L'Italia usa la **SDI API**; DE, FR e BE usano la [Invoice API](https://console.openapi.com/apis/invoice/documentation) (`invoice.openapi.com`): il token deve avere anche i suoi scope. Il plugin legge l'XML UBL di ZenShop e lo invia come JSON, con il PDF allegato. **Mai provato contro la sandbox Openapi.**

| | Identificativo registrato |
|---|---|
| Germania | `DE` + 9 cifre (partita IVA) |
| Francia | SIRET o SIREN delle impostazioni di fatturazione elettronica, altrimenti il SIREN dalla partita IVA |
| Belgio | numero d'impresa di 10 cifre |

Per la registrazione servono via, CAP e città nelle impostazioni della fatturazione elettronica. L'esito viene letto da `GET /{paese}-invoices/{id}`; l'identificativo della trasmissione è `DE:<id>`.

**Non supportati:** clienti privati, clienti esteri, enti pubblici (Leitweg-ID, Chorus Pro), ricezione delle fatture dei fornitori, iscrizione all'Annuaire francese (necessaria per ricevere, a pagamento), Spagna. Openapi non indica il motivo di un rifiuto, e un rifiuto successivo alla consegna non viene letto. Il PDF allegato ha le diciture in inglese.

## Requisiti

- ZenShop con la fatturazione elettronica (schema FatturaPA 1.2.4) e, nell'interfaccia dell'intermediario, la firma `fetch_receipts(transmission_ids)`, l'errore `EInvoiceDeliveryUnknownError` (invio dall'esito incerto), il salvataggio del tentativo prima dell'invio (migrazione `0379`) e la proprietà `is_test` (intermediario di prova). Con un ZenShop precedente il plugin non si carica.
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
   | Partita IVA su Openapi | Facoltativa. Vuota: la partita IVA del negozio delle impostazioni fiscali, senza prefisso `IT`. Si può indicare anche un codice fiscale, che resta intero. |

3. **Registrazione della partita IVA** (una volta sola). Apri la pagina **Openapi SDI** nella sidebar e premi **Registra la partita IVA**. Ragione sociale ed email sono già compilate con i dati di fatturazione elettronica e l'email del negozio. La partita IVA viene registrata senza firma digitale e senza conservazione a norma, che dal 2027 costa 30 € l'anno per partita IVA.
4. **Intermediario.** In **Impostazioni** > **Fatturazione elettronica** scegli **Openapi SDI** come intermediario.

### Ricevute

ZenShop scarica le ricevute dello SdI (RC consegnata, NS scartata, MC mancata consegna…) ogni 30 minuti, solo per le fatture ancora in attesa di esito. L'intervallo si cambia con `EINVOICE_RECEIPTS_INTERVAL_SECONDS` nel `.env` di ZenShop (`0` = solo a mano, con il pulsante della pagina **Fatture**). Una fattura scartata mostra gli errori dello SdI e si può correggere e inviare di nuovo.

Sandbox e produzione hanno registrazioni separate: dopo il passaggio in produzione bisogna registrare di nuovo la partita IVA e scegliere **Openapi SDI** come intermediario (in sandbox è **Openapi SDI (sandbox)**, con id `openapi_sdi_sandbox`). Le ricevute delle prove non vengono cercate in produzione.

Il plugin in sandbox si dichiara intermediario di prova (`is_test`): i suoi invii non segnano la fattura come inviata e non bloccano quello vero in produzione.

### Prova in sandbox

1. Impostazioni del plugin: token della sandbox, **Sandbox** acceso.
2. Pagina **Openapi SDI**: registra la partita IVA.
3. **Impostazioni** > **Fatturazione elettronica**: abilitata, intermediario **Openapi SDI (sandbox)**.
4. Emetti una fattura e inviala dalla pagina **Fatture**: la trasmissione prende l'uuid di Openapi.
5. Simula l'esito con l'uuid della fattura:
   ```bash
   curl -X POST https://test.sdi.openapi.it/simulate/customer-notification \
     -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"uuid": "<uuid>", "notification": "NS"}'
   ```
6. **Scarica ricevute** nella pagina Fatture: la fattura passa a "scartata" con gli errori. Ripeti con `"RC"` su un'altra fattura per "consegnata".

Da verificare in questa prova: se Openapi mantiene il `ProgressivoInvio` e l'`IdTrasmittente` dell'XML di ZenShop, e il formato reale delle notifiche (`lista_errori`).

### Errori frequenti

| Messaggio | Causa |
|---|---|
| Partita IVA già registrata da un altro account Openapi | Errore 615: la partita IVA è legata a un altro account. Va liberata da lì o tramite il supporto Openapi. |
| Openapi ha rifiutato il token di accesso | Token scaduto, sbagliato o senza gli scope SDI dell'ambiente scelto. |
| Openapi potrebbe aver ricevuto il file | Risposta persa, errore del server o senza uuid. ZenShop registra l'invio come **Esito incerto** e blocca il reinvio. Controlla nella console Openapi, poi nella pagina **Fatture** conferma: se il file è arrivato inserisci il suo uuid, altrimenti puoi reinviare. |
| Openapi non può inviare documenti in questo formato | Paese diverso da Italia, Germania, Francia e Belgio, o formato per la Pubblica Amministrazione. L'invio non parte. |
| Il venditore della fattura non è la partita IVA impostata per Openapi | La partita IVA delle impostazioni del plugin è diversa da quella della fattura. L'invio non parte. |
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
| `openapi_sdi/transmitter.py` | Intermediario per il core (`IEInvoiceTransmitter`): invio e ricevute |
| `openapi_sdi/seller.py` | Lettura del venditore dall'XML, per il controllo della partita IVA |
| `openapi_sdi/ubl.py` | Lettura della fattura UBL di ZenShop |
| `openapi_sdi/invoice_payload.py` | Fattura UBL convertita nel JSON della Invoice API |
| `openapi_sdi/invoice_api.py` | Client HTTP della Invoice API (DE, FR, BE) |
| `openapi_sdi/countries.py` | Paesi e identificativi |
| `openapi_sdi/notifications.py` | Notifiche SdI di Openapi convertite in ricevute ZenShop |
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
