"""Repairs entries asking the user to name the devices that were found automatically."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import CONF_ADDRESS, DOMAIN, MAX_ADDRESS, has_default_name


def _issue_id(entry_id: str, address: int) -> str:
    return f"{entry_id}_unnamed_{address}"


def async_sync_name_issues(
    hass: HomeAssistant, entry_id: str, bus_title: str, devices: Iterable[dict[str, Any]]
) -> None:
    """One issue per device that still has its placeholder name; none for the others."""
    pending = {d[CONF_ADDRESS] for d in devices if has_default_name(d)}
    for address in range(1, MAX_ADDRESS + 1):
        if address in pending:
            ir.async_create_issue(
                hass,
                DOMAIN,
                _issue_id(entry_id, address),
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="device_needs_name",
                translation_placeholders={"address": str(address), "bus": bus_title},
            )
        else:
            ir.async_delete_issue(hass, DOMAIN, _issue_id(entry_id, address))


def async_delete_name_issues(hass: HomeAssistant, entry_id: str) -> None:
    async_sync_name_issues(hass, entry_id, "", [])
