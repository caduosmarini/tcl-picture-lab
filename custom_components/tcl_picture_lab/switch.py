"""Opt-in CEC, blue-light filter and automatic backlight switches."""

from .extra_entities import switches


async def async_setup_entry(hass, entry, async_add_entities):
    if entities := switches(entry.runtime_data, entry.entry_id):
        async_add_entities(entities)
