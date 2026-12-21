"""Names and flags of the sound devices. Run with: python -m pytest tests"""

from ngc import headphones, headset_mic
from ngc.pulse import device_properties


def test_whole_name_is_quoted_and_device_is_not_virtual():
    props = device_properties("Pro Controller 2 \"It's\"", "headphone", "audio-headphones")
    assert props.startswith("'device.description=\"Pro Controller 2 Its\" ")
    assert props.endswith("'") and props.count("'") == 2 and props.count('"') == 2
    assert "node.virtual=false" in props


def test_both_devices_use_them(monkeypatch):
    calls = []

    class Result:
        returncode, stdout, stderr = 0, "1", ""

    for module in (headphones, headset_mic):
        monkeypatch.setattr(module.subprocess, "run", lambda args, **k: calls.append(args) or Result)
    speaker = headphones.VirtualSpeaker("s", "Pro Controller 2 Headphones")
    mic = headset_mic.VirtualMic("m", "Pro Controller 2 Headset Mic")
    speaker.close()
    mic.close()
    loads = [c for c in calls if "load-module" in c]
    assert 'sink_properties=\'device.description="Pro Controller 2 Headphones" ' in loads[0][-1]
    assert 'source_properties=\'device.description="Pro Controller 2 Headset Mic" ' in loads[1][-1]
