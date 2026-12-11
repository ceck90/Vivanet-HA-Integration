"""Constants for the VivaNET Bus integration."""

from __future__ import annotations

DOMAIN = "vivanet"

CONNECTION_SERIAL = "serial"
CONNECTION_TCP = "tcp"

# config entry data
CONF_CONNECTION = "connection"
CONF_SERIAL_PORT = "serial_port"
CONF_PROTOCOL_VERSION = "protocol_version"
CONF_SERVER_ADDRESS = "server_address"

# config entry options
CONF_DEVICES = "devices"
CONF_POLL_INTERVAL = "poll_interval"
CONF_TIMEOUT_MS = "timeout_ms"
CONF_RETRIES = "retries"
CONF_WEATHER_ENTITY = "weather_entity"

# device dict keys (inside CONF_DEVICES)
CONF_ADDRESS = "address"
CONF_NAME = "name"
CONF_MODEL = "model"
CONF_DOMUS = "domus"
CONF_CA20 = "ca20_mode"

MODEL_FREENET = "FREENET MK3"
MODEL_FREESOURCE = "FREESource MK3"
MODELS = [MODEL_FREENET, MODEL_FREESOURCE]

DEFAULT_PORT = 8899
DEFAULT_PROTOCOL_VERSION = 3
DEFAULT_SERVER_ADDRESS = 0
DEFAULT_POLL_INTERVAL = 5  # seconds between two full polling cycles
DEFAULT_TIMEOUT_MS = 300
DEFAULT_RETRIES = 2

MAX_DEVICES_PER_BUS = 31
#: an unreachable device is polled only once every N cycles
UNAVAILABLE_BACKOFF_CYCLES = 6
WEATHER_PUSH_MINUTES = 5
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

ATTR_PRIORITY = "priority"
ATTR_MESSAGE = "message"
SERVICE_SEND_MESSAGE = "send_message"
