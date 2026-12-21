"""Properties for the PipeWire / PulseAudio devices the bridge creates."""

from __future__ import annotations


def device_properties(description: str, form_factor: str, icon: str) -> str:
    """The value for a module's sink_properties= or source_properties=.

    The quotes keep the whole name (a bare one ends at the first space).
    PipeWire marks pipe devices as virtual, which hides them in KDE's sound
    settings; there's a real headphone jack behind these, so say so."""
    name = description.replace("\\", "").replace('"', "").replace("'", "")
    return (f"'device.description=\"{name}\" node.virtual=false device.class=sound "
            f"device.form_factor={form_factor} device.icon_name={icon}'")
