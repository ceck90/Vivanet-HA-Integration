"""Config flow: one entry per bus; devices are managed through the options flow."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import selector

from . import build_transport
from .bus import BusConnectionError, VivaNetBus, VivaNetError
from .const import (
    CONF_ADDRESS,
    CONF_AUTO_DISCOVERY,
    CONF_CA20,
    CONF_CONNECTION,
    CONF_DEVICES,
    CONF_DOMUS,
    CONF_IGNORED,
    CONF_LINKS,
    CONF_MODEL,
    CONF_NAME,
    CONF_POLL_INTERVAL,
    CONF_PROTOCOL_VERSION,
    CONF_RETRIES,
    CONF_SERIAL_PORT,
    CONF_SERVER_ADDRESS,
    CONF_TIMEOUT_MS,
    CONF_WEATHER_ENTITY,
    CONNECTION_SERIAL,
    CONNECTION_TCP,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_PORT,
    DEFAULT_PROTOCOL_VERSION,
    DEFAULT_RETRIES,
    DEFAULT_SERVER_ADDRESS,
    DEFAULT_TIMEOUT_MS,
    DOMAIN,
    DOMUS_LINK_FIELDS,
    DOMUS_LINK_SETPOINT,
    DOMUS_LINK_SWITCH_FIELDS,
    DOMUS_LINK_VALUE_FIELDS,
    MAX_DEVICES_PER_BUS,
    MODEL_FREENET,
    MODELS,
    has_default_name,
    supports_v3_features,
    new_device_entry,
)

_LOGGER = logging.getLogger(__name__)

_VERSION_OPTIONS = [
    selector.SelectOptionDict(value="3", label="V3 - FREENET MK3 / FREESource MK3"),
    selector.SelectOptionDict(value="2", label="V2 - FREE MK3"),
    selector.SelectOptionDict(value="1", label="V1 - RC20 / FREENET / FREENET MK2 / iFREE MK2"),
]


def _list_serial_ports() -> list[str]:
    try:
        from serial.tools import list_ports  # noqa: PLC0415

        return sorted(
            {
                p.device
                for p in list_ports.comports()
                if p.device
            }
        )
    except Exception:  # noqa: BLE001 - port listing is only a convenience
        return []


def _box(minimum: int, maximum: int) -> selector.NumberSelector:
    """A numeric input box (not a slider)."""
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum, max=maximum, step=1, mode=selector.NumberSelectorMode.BOX
        )
    )


def _addr_selector() -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(min=1, max=127, step=1, mode=selector.NumberSelectorMode.BOX)
    )


class VivaNetConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._pending_title: str = ""
        self._pending_error: str = ""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> VivaNetOptionsFlow:
        return VivaNetOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["serial", "tcp"])

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the serial port or the gateway of a bus, or switch between the two."""
        return self.async_show_menu(step_id="reconfigure", menu_options=["serial", "tcp"])

    def _current_data(self) -> dict[str, Any]:
        """Data of the entry being reconfigured, to prefill the forms."""
        if self.source != SOURCE_RECONFIGURE:
            return {}
        return dict(self._get_reconfigure_entry().data)

    async def async_step_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._data = {
                CONF_CONNECTION: CONNECTION_SERIAL,
                CONF_SERIAL_PORT: user_input[CONF_SERIAL_PORT].strip(),
            }
            return await self._async_connection_done()
        ports = await self.hass.async_add_executor_job(_list_serial_ports)
        schema = vol.Schema(
            {
                vol.Required(CONF_SERIAL_PORT): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=ports,
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="serial",
            data_schema=self.add_suggested_values_to_schema(schema, self._current_data()),
        )

    async def async_step_tcp(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._data = {
                CONF_CONNECTION: CONNECTION_TCP,
                CONF_HOST: user_input[CONF_HOST].strip(),
                CONF_PORT: int(user_input[CONF_PORT]),
            }
            return await self._async_connection_done()
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
            }
        )
        return self.async_show_form(
            step_id="tcp",
            data_schema=self.add_suggested_values_to_schema(schema, self._current_data()),
        )

    async def _async_connection_done(self) -> ConfigFlowResult:
        """A new bus goes on to its settings; an existing one is checked and updated."""
        if self.source != SOURCE_RECONFIGURE:
            return await self.async_step_bus()
        entry = self._get_reconfigure_entry()
        unique = self._unique_id(self._data)
        other = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, unique)
        if other is not None and other.entry_id != entry.entry_id:
            return self.async_abort(reason="already_configured")
        # Same link: it is in use by the running entry (many gateways accept one client
        # only), so there is nothing to try and nothing to change.
        if self._data.items() <= entry.data.items():
            return self.async_abort(reason="reconfigure_successful")
        return await self._async_check_and_finish()

    @staticmethod
    def _unique_id(data: dict[str, Any]) -> str:
        if data[CONF_CONNECTION] == CONNECTION_SERIAL:
            return data[CONF_SERIAL_PORT]
        return f"{data[CONF_HOST]}:{data[CONF_PORT]}"

    async def async_step_bus(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            data = {
                **self._data,
                CONF_PROTOCOL_VERSION: int(user_input[CONF_PROTOCOL_VERSION]),
                CONF_SERVER_ADDRESS: int(user_input[CONF_SERVER_ADDRESS]),
            }
            await self.async_set_unique_id(self._unique_id(data))
            self._abort_if_unique_id_configured()

            self._data = data
            self._pending_title = user_input[CONF_NAME]
            return await self._async_check_and_finish()

        return self.async_show_form(
            step_id="bus",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default="VivaNET"): str,
                    vol.Required(
                        CONF_PROTOCOL_VERSION, default=str(DEFAULT_PROTOCOL_VERSION)
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=_VERSION_OPTIONS, mode=selector.SelectSelectorMode.DROPDOWN
                        )
                    ),
                    vol.Required(
                        CONF_SERVER_ADDRESS, default=DEFAULT_SERVER_ADDRESS
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0, max=127, step=1, mode=selector.NumberSelectorMode.BOX
                        )
                    ),
                }
            ),
        )

    def _finish(self) -> ConfigFlowResult:
        if self.source == SOURCE_RECONFIGURE:
            return self._update_entry()
        return self.async_create_entry(
            title=self._pending_title,
            data=self._data,
            options={
                CONF_DEVICES: [],
                CONF_POLL_INTERVAL: DEFAULT_POLL_INTERVAL,
                CONF_TIMEOUT_MS: DEFAULT_TIMEOUT_MS,
                CONF_RETRIES: DEFAULT_RETRIES,
            },
        )

    def _update_entry(self) -> ConfigFlowResult:
        """Replace the connection, keeping the bus settings, devices and entities."""
        entry = self._get_reconfigure_entry()
        kept = {
            key: entry.data[key] for key in (CONF_PROTOCOL_VERSION, CONF_SERVER_ADDRESS)
        }
        result = self.async_update_and_abort(
            entry, unique_id=self._unique_id(self._data), data={**kept, **self._data}
        )
        # a loaded entry is reloaded by its update listener
        if not entry.update_listeners:
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return result

    async def _async_check_and_finish(self) -> ConfigFlowResult:
        """Try the link once; when it is down let the user retry or save anyway."""
        bus = VivaNetBus(build_transport(self._data))
        try:
            await bus.connect()
        except BusConnectionError as err:
            _LOGGER.debug("Cannot connect: %s", err)
            self._pending_error = str(err)
            return await self.async_step_offline()
        await bus.close()
        return self._finish()

    async def async_step_offline(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="offline",
            menu_options=["retry", "save_offline"],
            description_placeholders={"error": self._pending_error},
        )

    async def async_step_retry(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._async_check_and_finish()

    async def async_step_save_offline(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save the bus although it is unreachable; the integration keeps retrying."""
        return self._finish()


class VivaNetOptionsFlow(OptionsFlow):
    """Add / update / remove devices, scan the bus, tune polling and weather."""

    def __init__(self) -> None:
        self._options: dict[str, Any] | None = None
        self._found: list[int] = []
        self._edit_address: int = 0

    @property
    def options(self) -> dict[str, Any]:
        if self._options is None:
            self._options = {
                CONF_DEVICES: [],
                CONF_POLL_INTERVAL: DEFAULT_POLL_INTERVAL,
                CONF_TIMEOUT_MS: DEFAULT_TIMEOUT_MS,
                CONF_RETRIES: DEFAULT_RETRIES,
                **self.config_entry.options,
            }
            self._options[CONF_DEVICES] = list(self._options[CONF_DEVICES])
            self._options[CONF_IGNORED] = list(self._options.get(CONF_IGNORED, []))
        return self._options

    def _unignore(self, addresses: set[int]) -> None:
        ignored: list[int] = self.options[CONF_IGNORED]
        ignored[:] = [a for a in ignored if int(a) not in addresses]

    def _save(self) -> ConfigFlowResult:
        return self.async_create_entry(data=self.options)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        has_devices = bool(self.options[CONF_DEVICES])
        menu = ["add_device"]
        if has_devices:
            menu.append("edit_device")
        menu.append("scan")
        if has_devices:
            menu.append("remove_device")
        menu.append("settings")
        return self.async_show_menu(step_id="init", menu_options=menu)

    # -- add / edit ------------------------------------------------------------------

    def _validate_device(
        self, address: int, name: str, *, is_new: bool
    ) -> tuple[str, dict[str, str]]:
        """Return the cleaned name and the form errors (empty when valid)."""
        devices: list[dict[str, Any]] = self.options[CONF_DEVICES]
        name = name.strip()
        errors: dict[str, str] = {}
        if is_new and any(d[CONF_ADDRESS] == address for d in devices):
            errors[CONF_ADDRESS] = "address_exists"
        elif is_new and len(devices) >= MAX_DEVICES_PER_BUS:
            errors["base"] = "too_many_devices"
        if not name:
            errors[CONF_NAME] = "name_required"
        elif any(
            d[CONF_NAME].casefold() == name.casefold() and d[CONF_ADDRESS] != address
            for d in devices
        ):
            errors[CONF_NAME] = "name_exists"
        return name, errors

    def _store_device(self, address: int, name: str, user_input: dict[str, Any]) -> None:
        devices: list[dict[str, Any]] = self.options[CONF_DEVICES]
        previous = next((d for d in devices if d[CONF_ADDRESS] == address), {})
        entry = {
            CONF_ADDRESS: address,
            CONF_NAME: name,
            CONF_MODEL: user_input[CONF_MODEL],
            CONF_DOMUS: self._v3 and user_input.get(CONF_DOMUS, False),
            CONF_CA20: user_input.get(CONF_CA20, False),
        }
        # links to other entities only make sense with a Domus; keep them across edits
        if entry[CONF_DOMUS] and previous.get(CONF_LINKS):
            entry[CONF_LINKS] = previous[CONF_LINKS]
        devices[:] = [d for d in devices if d[CONF_ADDRESS] != address] + [entry]
        devices.sort(key=lambda d: d[CONF_ADDRESS])
        self._unignore({address})
        self._edit_address = address

    async def _async_saved(self, address: int) -> ConfigFlowResult:
        """After saving a device: a Domus gets the step that links its values to entities."""
        device = next(d for d in self.options[CONF_DEVICES] if d[CONF_ADDRESS] == address)
        if device.get(CONF_DOMUS):
            return await self.async_step_domus_links()
        return self._save()

    async def async_step_domus_links(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Link the Domus values the device cannot measure to entities of Home Assistant."""
        devices: list[dict[str, Any]] = self.options[CONF_DEVICES]
        address = self._edit_address
        device = next((d for d in devices if d[CONF_ADDRESS] == address), None)
        if device is None:
            return self._save()
        if user_input is not None:
            links = {f: user_input[f] for f in DOMUS_LINK_FIELDS if user_input.get(f)}
            if links:
                device[CONF_LINKS] = links
            else:
                device.pop(CONF_LINKS, None)
            return self._save()
        current = device.get(CONF_LINKS, {})
        value_selector = selector.EntitySelector(
            selector.EntitySelectorConfig(domain=["sensor", "input_number", "number"])
        )
        switch_selector = selector.EntitySelector(
            selector.EntitySelectorConfig(
                domain=["binary_sensor", "input_boolean", "switch", "light"]
            )
        )
        setpoint_selector = selector.EntitySelector(
            selector.EntitySelectorConfig(domain=["climate", "input_number", "number"])
        )
        selectors = {
            **dict.fromkeys(DOMUS_LINK_VALUE_FIELDS, value_selector),
            **dict.fromkeys(DOMUS_LINK_SWITCH_FIELDS, switch_selector),
            DOMUS_LINK_SETPOINT: setpoint_selector,
        }
        return self.async_show_form(
            step_id="domus_links",
            description_placeholders={"address": str(address), "name": device[CONF_NAME]},
            data_schema=vol.Schema(
                {
                    vol.Optional(f, description={"suggested_value": current.get(f)}): selectors[f]
                    for f in DOMUS_LINK_FIELDS
                }
            ),
        )

    @staticmethod
    def _device_fields(
        defaults: dict[str, Any] | None = None, v3: bool = True
    ) -> dict[Any, Any]:
        d = defaults or {}
        fields = {
            vol.Required(CONF_NAME, description={"suggested_value": d.get(CONF_NAME)}): str,
            vol.Required(CONF_MODEL, default=d.get(CONF_MODEL, MODEL_FREENET)): (
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=MODELS, mode=selector.SelectSelectorMode.DROPDOWN
                    )
                )
            ),
            vol.Optional(CONF_DOMUS, default=d.get(CONF_DOMUS, False)): bool,
            vol.Optional(CONF_CA20, default=d.get(CONF_CA20, False)): bool,
        }
        if not v3:  # the room controller (Domus) is a protocol V3 feature
            fields = {k: v for k, v in fields.items() if str(k) != CONF_DOMUS}
        return fields

    @property
    def _v3(self) -> bool:
        return supports_v3_features(self.config_entry.data[CONF_PROTOCOL_VERSION])

    async def async_step_add_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add a device by its bus address, with a name chosen by the user."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = int(user_input[CONF_ADDRESS])
            name, errors = self._validate_device(address, user_input[CONF_NAME], is_new=True)
            if not errors:
                self._store_device(address, name, user_input)
                return await self._async_saved(address)
        suggested = user_input or {}
        return self.async_show_form(
            step_id="add_device",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ADDRESS, description={"suggested_value": suggested.get(CONF_ADDRESS)}
                    ): _addr_selector(),
                    **self._device_fields(suggested, self._v3),
                }
            ),
        )

    async def async_step_edit_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the device to rename / reconfigure."""
        devices: list[dict[str, Any]] = self.options[CONF_DEVICES]
        if user_input is not None:
            self._edit_address = int(user_input[CONF_ADDRESS])
            return await self.async_step_edit_device_details()
        return self.async_show_form(
            step_id="edit_device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                selector.SelectOptionDict(
                                    value=str(d[CONF_ADDRESS]),
                                    label=(
                                        f"{d[CONF_NAME]} ({d[CONF_ADDRESS]})"
                                        + (" *" if has_default_name(d) else "")
                                    ),
                                )
                                for d in devices
                            ],
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_edit_device_details(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        devices: list[dict[str, Any]] = self.options[CONF_DEVICES]
        address = self._edit_address
        current = next((d for d in devices if d[CONF_ADDRESS] == address), None)
        if current is None:
            return await self.async_step_init()
        errors: dict[str, str] = {}
        if user_input is not None:
            name, errors = self._validate_device(address, user_input[CONF_NAME], is_new=False)
            if not errors:
                self._store_device(address, name, user_input)
                return await self._async_saved(address)
        return self.async_show_form(
            step_id="edit_device_details",
            errors=errors,
            description_placeholders={"address": str(address)},
            data_schema=vol.Schema(self._device_fields(user_input or current, self._v3)),
        )

    # -- scan ------------------------------------------------------------------------

    async def async_step_scan(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            runtime = getattr(self.config_entry, "runtime_data", None)
            if runtime is None:
                return self.async_show_form(
                    step_id="scan",
                    errors={"base": "cannot_connect"},
                    data_schema=vol.Schema({}),
                )
            bus = runtime.bus
            first, last = int(user_input["first"]), int(user_input["last"])
            devices: list[dict[str, Any]] = self.options[CONF_DEVICES]
            known = {d[CONF_ADDRESS] for d in devices}
            found: list[int] = []
            try:
                for address in range(first, last + 1):
                    if len(devices) + len(found) >= MAX_DEVICES_PER_BUS and address not in known:
                        break
                    try:
                        await bus.query(address, timeout=0.12, retries=0, probe=True)
                    except VivaNetError as err:
                        if isinstance(err, BusConnectionError):
                            raise
                        continue
                    found.append(address)
            except BusConnectionError:
                errors["base"] = "cannot_connect"
            else:
                for address in found:
                    if address not in known:
                        devices.append(new_device_entry(address))
                self._unignore(set(found))
                devices.sort(key=lambda d: d[CONF_ADDRESS])
                self._found = found
                return await self.async_step_scan_done()
        return self.async_show_form(
            step_id="scan",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required("first", default=1): _addr_selector(),
                    vol.Required("last", default=127): _addr_selector(),
                }
            ),
        )

    async def async_step_scan_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self._save()
        return self.async_show_form(
            step_id="scan_done",
            data_schema=vol.Schema({}),
            description_placeholders={
                "found": ", ".join(map(str, self._found)) or "-",
                "count": str(len(self._found)),
            },
        )

    # -- remove ----------------------------------------------------------------------

    async def async_step_remove_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        devices: list[dict[str, Any]] = self.options[CONF_DEVICES]
        if user_input is not None:
            drop = {int(a) for a in user_input["addresses"]}
            devices[:] = [d for d in devices if d[CONF_ADDRESS] not in drop]
            # do not let automatic discovery add them back; a manual scan clears this
            self.options[CONF_IGNORED] = sorted(set(self.options[CONF_IGNORED]) | drop)
            return self._save()
        return self.async_show_form(
            step_id="remove_device",
            data_schema=vol.Schema(
                {
                    vol.Required("addresses", default=[]): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                selector.SelectOptionDict(
                                    value=str(d[CONF_ADDRESS]),
                                    label=f"{d[CONF_NAME]} ({d[CONF_ADDRESS]})",
                                )
                                for d in devices
                            ],
                            multiple=True,
                        )
                    )
                }
            ),
        )

    # -- settings --------------------------------------------------------------------

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            for key in (CONF_POLL_INTERVAL, CONF_TIMEOUT_MS, CONF_RETRIES):
                self.options[key] = int(user_input[key])
            self.options[CONF_AUTO_DISCOVERY] = bool(user_input[CONF_AUTO_DISCOVERY])
            if self._v3 and user_input.get(CONF_WEATHER_ENTITY):
                self.options[CONF_WEATHER_ENTITY] = user_input[CONF_WEATHER_ENTITY]
            else:
                self.options.pop(CONF_WEATHER_ENTITY, None)
            return self._save()
        current = self.options
        schema: dict[Any, Any] = {
            vol.Required(CONF_POLL_INTERVAL, default=current[CONF_POLL_INTERVAL]): _box(1, 300),
            vol.Required(CONF_TIMEOUT_MS, default=current[CONF_TIMEOUT_MS]): _box(50, 2000),
            vol.Required(CONF_RETRIES, default=current[CONF_RETRIES]): _box(0, 5),
            vol.Required(
                CONF_AUTO_DISCOVERY, default=current.get(CONF_AUTO_DISCOVERY, True)
            ): bool,
            vol.Optional(
                CONF_WEATHER_ENTITY,
                description={"suggested_value": current.get(CONF_WEATHER_ENTITY)},
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="weather")),
        }
        if not self._v3:  # weather broadcast (0x11) is protocol V3 only
            schema.pop(next(k for k in schema if str(k) == CONF_WEATHER_ENTITY))
        return self.async_show_form(step_id="settings", data_schema=vol.Schema(schema))
