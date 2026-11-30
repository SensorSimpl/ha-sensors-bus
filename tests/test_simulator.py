"""The simulator's frames are understood by the parser and decoder."""

from __future__ import annotations

from sensorbus_bridge.decoder import decode
from sensorbus_bridge.framing import Frame, FrameParser, RejectedFrame

from simulator import bad_frames, build_sensors, encode_frame, temperature


def test_spec_example_matches_simulator_encoding():
    frame = encode_frame(1, 3, 0x12345678, temperature(23.5) + bytes([47]))
    assert frame == bytes.fromhex("9EAD") + b"010000000300000078563412EB002F" + bytes.fromhex(
        "D9EA"
    )


def test_all_simulated_input_is_classified(contract):
    parser = FrameParser(
        contract.framing.start, contract.framing.end, contract.framing.max_payload_chars
    )
    sensors = build_sensors(silent_after=60, silent_for=60)
    stream = b"".join(s.frame(0.0) for s in sensors)
    for cycle in range(5):
        stream += b"".join(bad_frames(cycle))
    stream += sensors[0].frame(1.0)  # resynchronises after the broken frames

    kinds = []
    for event in parser.feed(stream):
        if isinstance(event, RejectedFrame):
            kinds.append("rejected")
        else:
            assert isinstance(event, Frame)
            result = decode(event.payload, contract)
            kinds.append(type(result).__name__)
    assert kinds.count("Reading") == 5
    assert kinds.count("UnknownProfile") == 1
    # lowercase + wrong length -> invalid payloads; missing end + too long -> rejected
    assert kinds.count("InvalidPayload") == 2
    assert kinds.count("rejected") == 2


def test_silent_sensor_schedule():
    silent = build_sensors(silent_after=60, silent_for=30)[3]
    assert silent.frame(10) is not None
    assert silent.frame(70) is None
    assert silent.frame(95) is not None
