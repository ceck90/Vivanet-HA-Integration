# VivaNET Bus for Home Assistant

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ceck90&repository=Vivanet-HA-Integration&category=integration)

[![Add integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=vivanet)

[![Validate](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/validate.yml/badge.svg)](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/validate.yml)
[![Tests](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/tests.yml/badge.svg)](https://github.com/ceck90/Vivanet-HA-Integration/actions/workflows/tests.yml)

Custom integration for **Vivaldi FREENET MK3 / FREESource MK3 / FREE MK4** devices on the VivaNET RS485 bus
(protocol "VivaNET Bus v2.0 & v3.0 rel 3.00").

- Home Assistant is the **only master** on the bus and polls every device.
- **One bus = one config entry**, over a USB-RS485 adapter or an RS485-Ethernet TCP gateway, with up
  to **31 devices**. You can add as many buses as you like.
- Protocol V1, V2 and V3. The room controller (Domus), text messages and the weather broadcast need V3.

![Dashboard cards for one room and for all rooms](images/dashboard-cards.png)

> **Disclaimer:** this is an independent, community project. It is not affiliated with, endorsed or
> supported by Vivaldi. VIVALDI and VivaNET names and logos are trademarks of their respective owner
> and are used here only to identify the hardware this integration works with.

## Installation

**With HACS:** click the **Open in HACS** button above (or *HACS → ⋮ → Custom repositories*, paste
this repository's URL, category *Integration*), press **Download** and restart Home Assistant.

**Manually:** copy `custom_components/vivanet` to `/config/custom_components/` and restart.

## Connecting the bus

- **RS485-Ethernet gateway** (Waveshare, Elfin, USR...) in transparent *TCP server* mode, 57600 8N1.
- **USB-RS485 adapter** with automatic direction control (manual DE/RE control does not work). Use the
  stable path `/dev/serial/by-id/...`. In a Proxmox VM, pass the USB device through by Vendor/Device ID.

## Configuration

Add the integration with the **Add integration** button above (or *Settings → Devices & services →
Add integration → VivaNET Bus*) and choose the connection:

<img src="images/setup-connection.png" width="450" alt="Choice between serial adapter and TCP gateway">

Then set the **protocol version** (V3 for FREENET MK3 / FREESource MK3) and the **master address**
(default `0`, not used by any device). If the bus does not answer you can try again or save anyway:
the integration keeps retrying.

To change port, IP address or connection type later, open the bus menu (⋮) → *Reconfigure*. Devices,
entities and history are kept.

### Devices

Open *Configure* on the bus:

<img src="images/setup-options.png" width="300" alt="Options menu of the bus">

- **Add a device by address** (also while it is offline) or **scan the bus**.
- **Rename or edit a device:** name, model (**FREE MK4** has no Mic Input, Mic Output, Bus Mic Call and
  USB MP3) and room controller. `*` marks devices that still have the default name.
- **Remove devices.**
- **Polling and weather settings:** interval, timeout, retries, automatic discovery and a `weather`
  entity whose values are sent to the displays every 30 seconds.

<img src="images/setup-device.png" width="450" alt="Settings of a device">

With **automatic discovery** (on by default) addresses without a device are probed a few at a time.
A device that answers is added as "VivaNET *address*" and *Settings → Repairs* asks you to name it.
Devices you removed are not added again, unless you scan the bus.

## Entities

### Per device

| Platform | What |
|---|---|
| `media_player` | on/off, volume, mute, source, play/pause, track, title / album / station |
| `number` | treble, mid, bass (±10 dB), FM frequency |
| `button` | previous / next station, radio presets 1-6 |
| `sensor` | radio station, album, track, last seen |
| `binary_sensor` | contact inputs OC1, OC2, OC3/IL, online |
| `text` | message shown on the display (V3) |

### All devices (broadcast)

The bus device has the general commands, sent to every device with a single frame:

<img src="images/bus-device.png" width="300" alt="General controls on the bus device">

- media player **All devices**: on/off, volume, mute, source;
- buttons **Turn everything on / off**, **General volume**, **General mute**, **General source** and
  **Message to all** (V3), for dashboards and automations.

*On* means that at least one device is on; the volume shown is the average. Volume and mute share one
byte in the protocol, so **both give every device the same volume**.

### Diagnostics

The bus device also reports connection, bus status (`online`, `degraded`, `no_response`, `offline`),
devices online / offline, timeouts, link errors, retries, last error and last reply.

### Text messages

Up to 40 characters, V3 only. Besides the `text` entities there is an action, with a priority
(0 = standby screen only, 1 = pop-up, 2 = priority pop-up):

```yaml
action: vivanet.send_message
target:
  entity_id: media_player.living_room
data:
  message: "Dinner is ready"
  priority: 1
  broadcast: true # optional: every device of the bus
```

## Dashboard card

Add `/vivanet/vivanet-card.js` as a **JavaScript module** in *Settings → Dashboards → Resources*
(Advanced Mode), then add a manual card:

```yaml
type: custom:vivanet-card
entity: media_player.living_room # or the "All devices" player
name: Living room # optional
```

Playback controls appear for Bluetooth and USB, station controls and presets for FM and DAB.

## Room controller (Domus)

Enabled per device, it adds a sub-device with a thermostat, the room values, the heating status and
four spare outputs. Home Assistant **writes** these values to the device: link them to your own
entities in the step that follows the device settings, or set them from automations.

<img src="images/setup-room-controller.png" width="450" alt="Linking room controller values to entities">

- **Values and outputs** are sent when the entity changes, every 30 seconds and when the device comes
  back online. Temperatures are converted to °C.
- **Set point** works both ways, with a `climate`, `number` or `input_number`: a change on the device
  is copied to the entity and vice versa. At start and after an outage the entity wins. Only values
  between 5 and 35 °C are copied.

> The protocol document calls temperature, humidity, dew point and heating status "read-only" but
> also defines write flags for them: writing them still has to be confirmed on real hardware.

## How it works

Every 5 seconds (configurable) each device is queried in turn. A device that misses 2 cycles becomes
*unavailable* and is then queried less often; while the link is down, retries slow down up to one a
minute. Devices answer a command with their previous state, so the new value is shown at once and
confirmed by a query one second later. Date and time of Home Assistant are sent with every poll.

For troubleshooting, set the log level of `custom_components.vivanet` to `debug` to see every frame.
Payloads are documented only for V3: V1 and V2 use the same ones. Address configuration (0x12) and the
CA48 commands are not implemented.

## Development

```
pip install -r requirements_test.txt
pytest
```

`protocol.py`, `transport.py` and `bus.py` do not depend on Home Assistant.

## License

[PolyForm Strict License 1.0.0](LICENSE): free for **noncommercial** use (personal, research,
educational and similar). **Commercial use, redistribution and modification** of the software are
not permitted. This is a source-available license, not an open source one. For other uses, contact
the author.
