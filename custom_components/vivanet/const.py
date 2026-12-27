"""Constants for the VivaNET Bus integration."""

from __future__ import annotations

DOMAIN = "vivanet"

CONNECTION_SERIAL = "serial"
CONNECTION_TCP = "tcp"

# config entry data
CONF_CONNECTION = "connection"
CONF_SERIAL_PORT = "serial_port"
CONF_PROTOCOL_VERSION = "protocol_version"

#: Domus (0x05), general purpose string (0x06), weather (0x11) and fast config (0x12)
#: exist only in protocol V3 (document sections 11-15).
MIN_VERSION_V3_FEATURES = 3


def supports_v3_features(version: int) -> bool:
    return int(version) >= MIN_VERSION_V3_FEATURES

CONF_SERVER_ADDRESS = "server_address"

# config entry options
CONF_DEVICES = "devices"
CONF_POLL_INTERVAL = "poll_interval"
CONF_TIMEOUT_MS = "timeout_ms"
CONF_RETRIES = "retries"
CONF_WEATHER_ENTITY = "weather_entity"
CONF_AUTO_DISCOVERY = "auto_discovery"
#: addresses the user removed on purpose: auto discovery does not add them again
CONF_IGNORED = "ignored_addresses"

# device dict keys (inside CONF_DEVICES)
CONF_ADDRESS = "address"
CONF_NAME = "name"
CONF_MODEL = "model"
CONF_DOMUS = "domus"
CONF_CA20 = "ca20_mode"
#: Domus value -> source entity whose state Home Assistant sends to the device
CONF_LINKS = "links"

MODEL_FREENET = "FREENET MK3"
MODEL_FREESOURCE = "FREESource MK3"
MODEL_FREE_MK4 = "FREE MK4"
MODELS = [MODEL_FREENET, MODEL_FREESOURCE, MODEL_FREE_MK4]

DEFAULT_PORT = 8899
DEFAULT_PROTOCOL_VERSION = 3
DEFAULT_SERVER_ADDRESS = 0
DEFAULT_POLL_INTERVAL = 5  # seconds between two full polling cycles
DEFAULT_TIMEOUT_MS = 300
DEFAULT_RETRIES = 2

MAX_DEVICES_PER_BUS = 31
MAX_ADDRESS = 127

#: automatic discovery probes a few not yet configured addresses per polling cycle
DISCOVERY_PROBES_PER_CYCLE = 2
#: ... and more of them while the bus has no device at all, to fill it quickly
DISCOVERY_PROBES_EMPTY_BUS = 8
DISCOVERY_TIMEOUT = 0.12  # seconds; a QUERY reply takes a few ms
#: an unreachable device is polled only once every N cycles
UNAVAILABLE_BACKOFF_CYCLES = 6
WEATHER_PUSH_SECONDS = 30
DOMUS_PUSH_SECONDS = 30  # linked Domus values are re-sent this often (and when they change)
#: Domus values that can be linked to another entity (keys of CONF_LINKS)
DOMUS_LINK_VALUE_FIELDS = ("room_temp", "humidity", "dew_point", "temp1", "temp2")
#: ... and the On/Off ones: heating status and the four spare outputs
DOMUS_LINK_SWITCH_FIELDS = ("heating", "out1", "out2", "out3", "out4")
#: ... and the set point, the only one kept in step both ways (the user changes it on the device)
DOMUS_LINK_SETPOINT = "setpoint"
DOMUS_LINK_FIELDS = (DOMUS_LINK_SETPOINT, *DOMUS_LINK_VALUE_FIELDS, *DOMUS_LINK_SWITCH_FIELDS)
#: set points outside this range (°C) are "not set" and never copied to the other side
SETPOINT_MIN = 5.0
SETPOINT_MAX = 35.0
#: a device answers a WRITE with its previous state and applies the change within ~0.3 s:
#: meanwhile the written values are shown, then a query confirms what the device really did
WRITE_SETTLE_SECONDS = 1.0
#: while the serial port / gateway is unreachable, retry with a growing delay up to this
LINK_RETRY_MAX_SECONDS = 60

BUS_STATUS_ONLINE = "online"
BUS_STATUS_DEGRADED = "degraded"
BUS_STATUS_NO_RESPONSE = "no_response"
BUS_STATUS_OFFLINE = "offline"
BUS_STATUSES = [
    BUS_STATUS_ONLINE,
    BUS_STATUS_DEGRADED,
    BUS_STATUS_NO_RESPONSE,
    BUS_STATUS_OFFLINE,
]

ATTR_BROADCAST = "broadcast"
ATTR_PRIORITY = "priority"
ATTR_MESSAGE = "message"
ATTR_PRESET = "preset"
SERVICE_RECALL_RADIO_PRESET = "recall_radio_preset"
SERVICE_SEND_MESSAGE = "send_message"


def default_device_name(address: int) -> str:
    """Placeholder name of a device nobody has named yet."""
    return f"VivaNET {address}"


def has_default_name(device: dict[str, object]) -> bool:
    return device.get(CONF_NAME) == default_device_name(int(device[CONF_ADDRESS]))  # type: ignore[arg-type]


def new_device_entry(address: int) -> dict[str, object]:
    """Config of a device found on the bus: the user is asked to give it a name."""
    return {
        CONF_ADDRESS: address,
        CONF_NAME: default_device_name(address),
        CONF_MODEL: MODEL_FREENET,
        CONF_DOMUS: False,
        CONF_CA20: False,
    }
