# VivaNET Bus for Home Assistant

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ceck90&repository=Vivanet-HA-Integration&category=integration)

[![Add integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=vivanet)

[![Validate](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/validate.yml/badge.svg)](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/validate.yml)
[![Tests](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/tests.yml/badge.svg)](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/tests.yml)

Custom integration for **Vivaldi FREENET MK3 / FREESource MK3 / FREE MK4** devices on the VivaNET RS485 bus
(protocol "VivaNET Bus v2.0 & v3.0 rel 3.00").

- Home Assistant is the **only master** on the bus (it polls every slave).
- **One bus = one config entry**: add as many buses as you like, each with its own connection
  (USB-RS485 adapter or RS485-Ethernet TCP gateway), its own protocol version (V1 / V2 / V3, which
  changes the checksum algorithm) and up to **31 devices**.
- Addresses can repeat across different buses.

> **Disclaimer:** this is an independent, community project. It is not affiliated with, endorsed or
> supported by Vivaldi. VIVALDI and VivaNET names and logos are trademarks of their respective owner
> and are used here only to identify the hardware this integration works with.

## Installation

### With HACS (recommended)

1. Click the **Open in HACS** button above (the first time, Home Assistant asks for the address of your
   instance), then **Download**. Alternatively: *HACS → ⋮ → Custom repositories*, paste this
   repository's URL and choose the *Integration* category.
2. Restart Home Assistant.
3. Click **Add integration** above, or go to *Settings → Devices & services → Add integration →
   VivaNET Bus (Vivaldi)*.

### Manually

Copy the `custom_components/vivanet` folder to `/config/custom_components/`, restart Home Assistant
and add the integration as above.

### Connecting the bus (Proxmox)

Two options, equivalent for the integration:

- **RS485-Ethernet gateway** (Waveshare, Elfin, USR...) in transparent *TCP server* mode,
  57600 baud 8N1. Nothing to configure on the VM: in the integration choose "RS485-Ethernet gateway
  (TCP)" and enter host and port. This is the simplest option with Proxmox.
- **USB-RS485 adapter** on the Proxmox host: in Proxmox, *VM → Hardware → Add → USB Device* and pick
  the device (preferably by Vendor/Device ID, so it does not change if you move it to another port).
  Inside Home Assistant use the stable path `/dev/serial/by-id/...`. Adapters with automatic
  direction control need nothing else; adapters that require manual DE/RE pin control will not work.

### Configuration

1. Choose the connection type, then the **protocol version** (V3 for FREENET MK3 / FREESource MK3)
   and the **master address** (the sender address Home Assistant uses; default `0`, it must not match
   any device). If the bus cannot be reached, you can **try again** or **save anyway**: the
   integration keeps retrying in the background and the devices show as unavailable until the bus
   answers, so you can set everything up before the wiring is done.
   To change the serial port or the gateway address later (or to switch between serial and TCP),
   open the menu (⋮) of the bus entry and choose *Reconfigure*: devices, settings, entities and their
   history are kept. A new connection that does not answer can be retried or saved anyway.
2. Open *Configure* on the bus entry:
   - **Scan the bus for devices**: queries a range of addresses (~0.15 s each) and adds the ones
     that answer.
   - **Add a device by address**: bus address, a **name of your own** (required, unique on the bus),
     model and two options: *Room controller (Domus)* (enables room temperature/humidity/set point) and *CA20/21*
     (enables the matrix inputs as sources). **FREE MK4** hides Mic Input, Mic Output, Bus Mic Call
     and USB MP3. The device does not need to be online: an unreachable
     device is simply shown as unavailable until it answers.
   - **Rename or edit a device**: pick it from the list (devices that still have the default name are
     marked with `*`) to change its name, model and options. Home Assistant keeps the original
     `entity_id` of existing entities and shows the new name.
   - **Polling and weather settings**: interval, timeout, retries, automatic discovery and,
     optionally, a `weather` entity. Its current values (icon, temperature, humidity, pressure)
     are broadcast at startup and every 30 seconds, even if the weather entity has not changed.

## Entities per device

| Platform | What |
|---|---|
| `media_player` | on/off, volume (0-50) and mute, source, play/pause, track ±, title/album/station |
| `number` | treble, mid, bass (-10...+10 dB), FM frequency; with a room controller: room temperature, room humidity, dew point, 2 spare temperatures (**inputs**, see below; the spare ones are disabled by default) |
| `button` | station ±, radio presets 1-6 |
| `sensor` | radio station (RDS/DAB), album, track |
| `binary_sensor` | contact inputs OC1, OC2, OC3/IL |
| `switch` | (room controller only) heating status and 4 spare outputs: On/Off values written by Home Assistant (see below; the outputs are disabled by default) |
| `text` | (V3 only) Message: write a text and it is shown on the device display |
| `climate` | (room controller only) current temperature and humidity (the values written to the Domus, see below) and writable set point |

### VivaNET dashboard card

The card is bundled with the integration. In *Settings → Dashboards → Resources*, add
`/vivanet/vivanet-card.js` as a **JavaScript module**. The Resources menu requires Advanced Mode.
For YAML-managed resources, add the same URL with `type: module` to the Lovelace resources.

Add a manual card to your dashboard:

```yaml
type: custom:vivanet-card
entity: media_player.soggiorno
name: Soggiorno # optional
```

The card shows the title and album, reflects the device's power state, and puts the mute icon next
to the volume slider. Bluetooth and USB show play, pause and track navigation. FM and DAB show
station navigation and six buttons to recall stored stations. Other sources hide playback and
navigation controls.

### Room controller (Domus): values written by Home Assistant

The room controller entities (thermostat, values, heating and outputs) are grouped in their own
sub-device, **"NAME Room controller"**, below the node device; the node device keeps the rest
(tone, FM, inputs, status).

A Domus does not measure or switch anything on its own: the room temperature, the humidity, the dew
point, the two spare temperatures, the heating status and the four spare outputs are values that
**Home Assistant writes to the device** (write flags of the Domus command, `WriteFLAG_H`/`WriteFLAG_L`
in the protocol document). That is why they are `number` and `switch` entities, not sensors: until
something writes them, the device reports 0 (off).

You can write them in two ways:

- **Link them to other entities.** After saving a device with the room controller enabled, the options flow shows
  *Room controller values*: pick, for each value, the entity that provides it (a `sensor`, `number` or
  `input_number` for temperatures and humidity, e.g. a room temperature sensor; a `binary_sensor`,
  `input_boolean`, `switch` or `light` for heating status and outputs), or leave it empty. Home Assistant sends the value
  when the entity changes, every 5 minutes and when the device comes back online. Temperatures are
  converted to °C; On/Off fields follow `on`/`off`; unavailable, unknown or out-of-range states are ignored (the device keeps the last
  value). You can change the links later with *Rename or edit a device*.
- **Write the entities yourself** (`number.set_value`, `switch.turn_on`/`turn_off`), e.g. from an
  automation.

The **set point** can also be changed on the device, so its link works **both ways**: pick a
`climate`, `number` or `input_number` in *Room controller values*. A change on the device is written
to that entity, and a change of the entity is written to the device (°F is converted). At start and
when the device comes back online the entity wins. Values outside 5-35 °C are not copied. Without a
link, the set point is changed with the `climate` entity of the room controller.

> The protocol document marks room temperature, humidity, dew point and the heating status as
> "read-only" in the text of the Domus command, but the same page defines write flags for them. This
> integration writes them (the flags are the ones in the table); please confirm on a real Domus.

### Bus and device status

Every bus is a device of its own, with diagnostic entities:

| Entity | What |
|---|---|
| `binary_sensor` Connection | the serial port / TCP gateway is reachable |
| `sensor` Bus status | `online`, `degraded` (some devices do not answer), `no_response` (the link is up but nobody answers), `offline` (the link is down) |
| `sensor` Devices online / offline | how many configured devices answer |
| `sensor` Timeouts, Link errors, Retries | counters since Home Assistant started (retries are disabled by default) |
| `sensor` Last error, Last reply | the last failure (with its time as attribute) and when a device last answered |

Every device also has **Online** (with `failures` and `last_error` attributes) and **Last seen**.
They stay available while the device is offline, unlike the other entities of the device.

While the link is down, Home Assistant retries with a growing delay (the polling interval, doubling up
to 60 s) instead of hammering the port or the gateway. Status changes are written to the log
(`custom_components.vivanet`).

> **Protocol V3 only.** The room controller (Domus), text messages (`vivanet.send_message`), the
> weather broadcast and fast config exist only in protocol V3 (FREENET MK3 / FREESource MK3). On a V1/V2 bus
> the options flow hides the room controller and weather options, no room controller entities are
> created and `send_message` returns an error.

Every device has a `text` entity, **Message** (V3 only): write a text (max 40 characters) and it is shown as a
pop-up on the display. The entity keeps the last text sent. For automations use the service
`vivanet.send_message`, which also lets you choose the priority.

Service `vivanet.send_message` (on a `media_player`): shows a text (max 40 characters) on the display;
priority 0 = standby only, 1 = pop-up, 2 = priority pop-up.

Home Assistant's local date and time (hour, minute, day, month, year) are sent to the devices in every
QUERY and WRITE, i.e. on every poll.

## General commands (broadcast)

Every bus with at least one device has a media player **All devices** (on the bus device): on/off,
volume, mute and source for all the devices at once, with a single broadcast frame (address 254).

- The same commands also exist as single entities, for dashboards and automations: buttons
  **Turn everything on / off**, number **General volume** (0-50), switch **General mute**, select
  **General source** and, on V3, text **Message to all**.
- The state is *on* if any device is on; the volume shown is the average.
- The protocol keeps volume and mute in the same byte, so **volume and mute give every device the
  same level**.
- The source list contains only the sources that every device has.
- `vivanet.send_message` sends a text to every device when the target is **All devices**, or with
  `broadcast: true` on any device of the bus.
- Devices do not answer a broadcast: the new values are shown at once and then each device is queried.

## Automatic discovery

With *Discover devices automatically* on (the default), every polling cycle also sends a QUERY to a few
addresses that have no configured device. Addresses are visited in rotation: 2 per cycle (about 5
minutes for the whole range with the default interval), 8 per cycle while the bus has no device at all.
A device that answers is added with the placeholder name "VivaNET" followed by its address (for
example "VivaNET 12") and a notice appears in *Settings → Repairs* asking you to give it a name: use
*Configure → Rename or edit a device*. The notice disappears once the device has a name of your own.
You can also add devices yourself by address (see above), with or without discovery. Notes:

- Probing starts only after the setup is complete and the link works.
- A device you remove is not added again automatically; *Scan the bus for devices* (manual) adds it
  back.
- Failed probes do not count as bus errors.
- The limit of 31 devices per bus applies.

## How polling works

On every cycle (default 5 s) Home Assistant queries each device in sequence (QUERY 0x01). For FM, DAB,
USB and Bluetooth it requests album and track; for radio the track title is also the station name.
With Domus it also reads command 0x05. Commands go through the same queue (one frame at a time).
WRITE and Domus write replies update the reported state immediately without another QUERY.
A device that does not answer for 2 cycles becomes
*unavailable* and is queried only 1 cycle out of 6.

## Assumptions to verify on first start

The vendor PDF is well made but has a few ambiguous points; I chose the most consistent
interpretation, which is **to be confirmed on the real bus** (enable the log
`custom_components.vivanet: debug` to see every TX/RX frame in hex):

1. **Length field** = bytes following the field itself (sender + command + payload + checksum), i.e.
   `len(payload) + 3`. It is the only reading consistent with the declared frame lengths (e.g. a
   15-byte query → 12).
2. **Master address**: the PDF does not say which one to use. Default `0`; if the devices do not
   answer, try a different value (e.g. 100 or 126) in the configuration.
3. **Broadcast / address 254** (weather): sent as byte `0xFE` (broadcast flag + 0x7E).
4. **Byte offsets**: in some PDF tables the indexes in square brackets are off by one (e.g. a
   duplicated "Byte 2 [6]" in the QUERY). I followed the field order and the total length, not the
   indexes. For the **WRITE** (27 bytes) and the **reply** (16 bytes) order and lengths match.
5. **Obvious typos**: in the ALBUM CHNG field of QUERY/WRITE (CA20/21 matrix only) value 02 is
   described as "next track" instead of track/album: I do not use it. In command 0x04 I use
   0x01 = next and 0x02 = previous, as in the table. The Domus query says "no payload bytes set to
   0", read as "all payload bytes set to 0". The outdoor temperature of the weather data is declared
   "signed char" but takes 2 bytes (H/L, °C×100, two's complement).
6. **Header retry flags**: left at 0; retries are handled by the master (the "Retries" option).
7. **V1 and V2 versions**: the PDF documents checksum and framing, but payloads are described only
   for V3 devices. The same payloads are used with V1/V2.
8. **Command 0x12** (address configuration) and the **CA48 commands (0x1F, 0x20)** are not
   implemented.

## Development and tests

```
pip install -r requirements_test.txt
pytest
```

The tests cover CRC (with the CRC-8/MAXIM check vector), frames and parser with resynchronization, all
payloads, the bus with simulated slaves (timeout, retry, echo, noise) and the integration on a real
Home Assistant core (setup, controls, two buses, config flow, scan).
`custom_components/vivanet/protocol.py`, `transport.py` and `bus.py` do not depend on Home Assistant
and can be used on their own.

## License

[PolyForm Strict License 1.0.0](LICENSE): free for **noncommercial** use (personal, research,
educational and similar). **Commercial use, redistribution and modification** of the software are
not permitted. This is a source-available license, not an open source one. For other uses, contact
the author.
