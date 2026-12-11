# VivaNET Bus per Home Assistant

[![Apri in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ceck90&repository=Vivanet-HA-Integration&category=integration)

[![Aggiungi integrazione](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=vivanet)

[![Validate](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/validate.yml/badge.svg)](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/validate.yml)
[![Tests](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/tests.yml/badge.svg)](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/tests.yml)

Integrazione custom per i dispositivi **Vivaldi FREENET MK3 / FREESource MK3** sul bus RS485 VivaNET
(protocollo "VivaNET Bus v2.0 & v3.0 rel 3.00").

- Home Assistant è **l'unico master** del bus (polling di tutti gli slave).
- **Un bus = una voce di configurazione**: puoi aggiungere quanti bus vuoi, ciascuno con la sua
  connessione (adattatore USB-RS485 oppure gateway RS485-Ethernet TCP), la sua versione di protocollo
  (V1 / V2 / V3, cambia l'algoritmo di checksum) e fino a **31 dispositivi**.
- Gli indirizzi possono ripetersi su bus diversi.

## Installazione

### Con HACS (consigliato)

1. Clicca il pulsante **Apri in HACS** qui sopra (la prima volta Home Assistant chiede l'indirizzo
   della tua istanza), poi **Scarica**. In alternativa: *HACS → ⋮ → Repository personalizzati*, incolla
   l'URL di questo repository e scegli la categoria *Integrazione*.
2. Riavvia Home Assistant.
3. Clicca **Aggiungi integrazione** qui sopra, oppure vai in *Impostazioni → Dispositivi e servizi →
   Aggiungi integrazione → VivaNET Bus (Vivaldi)*.

### A mano

Copia la cartella `custom_components/vivanet` in `/config/custom_components/`, riavvia Home Assistant
e aggiungi l'integrazione come sopra.

### Collegamento del bus (Proxmox)

Due strade, equivalenti per l'integrazione:

- **Gateway RS485-Ethernet** (Waveshare, Elfin, USR...) in modalità *TCP server* trasparente,
  57600 baud 8N1. Nessuna configurazione sulla VM: nell'integrazione scegli "Gateway TCP" e inserisci
  host e porta. È la soluzione più semplice con Proxmox.
- **Adattatore USB-RS485** sull'host Proxmox: in Proxmox, *VM → Hardware → Add → USB Device* e scegli
  il dispositivo (meglio per Vendor/Device ID, così non cambia se lo sposti di porta). Dentro Home
  Assistant usa il percorso stabile `/dev/serial/by-id/...`. Con adattatori a direzione automatica
  non serve altro; con quelli che richiedono il pin DE/RE manuale non funzionerà.

### Configurazione

1. Scegli il tipo di connessione, poi **protocollo** (V3 per FREENET MK3 / FREESource MK3) e
   **indirizzo del master** (quello che Home Assistant usa come mittente; di default `0`, non deve
   coincidere con un dispositivo).
2. Apri *Configura* sulla voce del bus:
   - **Cerca dispositivi sul bus**: interroga un intervallo di indirizzi (~0,15 s ciascuno) e aggiunge
     quelli che rispondono.
   - **Aggiungi o modifica un dispositivo**: nome, modello e due opzioni: *Domus* (abilita
     temperatura/umidità/setpoint ambiente) e *CA20/21* (abilita gli ingressi della matrice come
     sorgenti).
   - **Polling e meteo**: intervallo, timeout, tentativi e, facoltativo, un'entità `weather` i cui dati
     (icona, temperatura, umidità, pressione) vengono inviati in broadcast ai dispositivi ogni 5 minuti.

## Entità per ogni dispositivo

| Piattaforma | Cosa |
|---|---|
| `media_player` | on/off, volume (0-50) e mute, sorgente, play/pausa, brano ±, titolo/album/stazione |
| `number` | alti, medi, bassi (-10...+10 dB), frequenza FM |
| `button` | stazione ±, album ±, memorie radio 1-6 |
| `sensor` | stazione radio (RDS/DAB), album, brano; con Domus: temperatura, umidità, punto di rugiada, 2 temperature ausiliarie (disabilitate di default) |
| `binary_sensor` | ingressi a contatto OC1, OC2, OC3/IL; con Domus: riscaldamento e 4 uscite ausiliarie (disabilitate) |
| `climate` | (solo Domus) temperatura ambiente, umidità e setpoint scrivibile |

Servizio `vivanet.send_message` (su un `media_player`): mostra un testo (max 40 caratteri) sul display;
priorità 0 = solo standby, 1 = pop-up, 2 = pop-up prioritario.

La data/ora di Home Assistant viene inviata ai dispositivi a ogni interrogazione.

## Come funziona il polling

A ogni ciclo (default 5 s) HA interroga ogni dispositivo in sequenza (QUERY 0x01). Se la sorgente è
radio chiede il nome stazione, se è USB/Bluetooth album e brano, e con Domus legge anche il comando
0x05. I comandi dell'utente passano nella stessa coda (un solo frame alla volta sul bus) e la risposta
del dispositivo aggiorna subito lo stato. Un dispositivo che non risponde per 2 cicli diventa
*non disponibile* e viene interrogato solo 1 ciclo su 6.

## Ipotesi da verificare al primo avvio

Il PDF è ben fatto ma ha qualche punto ambiguo; ho scelto l'interpretazione più coerente e **da confermare
sul bus reale** (abilita il log `custom_components.vivanet: debug` per vedere ogni frame TX/RX in hex):

1. **Campo lunghezza** = byte che seguono il campo stesso (mittente + comando + payload + checksum),
   cioè `len(payload) + 3`. È l'unica lettura coerente con le lunghezze di frame dichiarate (es. query
   da 15 byte → 12).
2. **Indirizzo del master**: il PDF non indica quale usare. Default `0`; se i dispositivi non
   rispondono prova un valore diverso (es. 100 o 126) nella configurazione.
3. **Broadcast / indirizzo 254** (meteo): inviato come byte `0xFE` (flag broadcast + 0x7E).
4. **Offset dei byte**: in alcune tabelle del PDF gli indici tra parentesi quadre sono sfasati di uno
   (es. "Byte 2 [6]" duplicato nella QUERY). Ho seguito l'ordine dei campi e la lunghezza totale, non
   gli indici. Per la **WRITE** (27 byte) e la **risposta** (16 byte) ordine e lunghezze tornano.
5. **Refusi evidenti**: nel campo ALBUM CHNG di QUERY/WRITE (solo matrice CA20/21) il valore 02 è
   descritto come "next track" invece che brano/album: non lo uso. Nel comando 0x04 uso 0x01 =
   successivo e 0x02 = precedente come da tabella. La query Domus dice "no payload bytes set to 0",
   inteso come "tutti i byte di payload a 0". La temperatura esterna del meteo è dichiarata
   "signed char" ma occupa 2 byte (H/L, °C×100, complemento a 2).
6. **Retry flag dell'header**: lasciati a 0; i tentativi li gestisce il master (opzione "Retries").
7. **Versioni V1 e V2**: il PDF documenta checksum e framing, ma i payload sono descritti solo per i
   dispositivi V3. Con V1/V2 vengono usati gli stessi payload.
8. Il **comando 0x12** (configurazione indirizzi) e i comandi **CA48 (0x1F, 0x20)** non sono
   implementati.

## Sviluppo e test

```
pip install pytest pytest-asyncio pytest-homeassistant-custom-component
pytest
```

I test coprono CRC (con il vettore di controllo CRC-8/MAXIM), frame e parser con
risincronizzazione, tutti i payload, il bus con slave simulati (timeout, retry, eco, rumore) e
l'integrazione su un core Home Assistant reale (setup, controlli, due bus, config flow, scan).
`custom_components/vivanet/protocol.py`, `transport.py` e `bus.py` non dipendono da Home Assistant e
si possono usare da soli.
