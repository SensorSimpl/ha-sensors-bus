"""Frame parser and payload decoding (SPEC sections 2 and 11: parser)."""

from __future__ import annotations

from sensorbus_bridge.decoder import InvalidPayload, Reading, decode
from sensorbus_bridge.framing import Frame, FrameParser, RejectedFrame
from sensorbus_bridge.ids import SensorIdentity

from conftest import END, START, frame, hum, payload, temp


def make_parser(contract) -> FrameParser:
    f = contract.framing
    return FrameParser(f.start, f.end, f.max_payload_chars)


def frames(events):
    return [e for e in events if isinstance(e, Frame)]


def rejected(events):
    return [e for e in events if isinstance(e, RejectedFrame)]


def test_spec_example_frame(contract):
    raw = START + b"010000000300000078563412EB002F" + END
    events = make_parser(contract).feed(raw)
    assert events == [Frame(b"010000000300000078563412EB002F")]
    reading = decode(events[0].payload, contract)
    assert isinstance(reading, Reading)
    assert reading.identity == SensorIdentity(1, 3, 0x12345678)
    assert reading.values == {"temperature": 23.5, "humidity": 47}


def test_profile_1_1_temperature(contract):
    reading = decode(payload(1, 1, 7, temp(21.3)), contract)
    assert isinstance(reading, Reading)
    assert reading.values == {"temperature": 21.3}


def test_profile_1_2_humidity(contract):
    reading = decode(payload(1, 2, 8, hum(55)), contract)
    assert isinstance(reading, Reading)
    assert reading.values == {"humidity": 55}
    assert isinstance(reading.values["humidity"], int)


def test_negative_temperature_spec_example(contract):
    # -5.5 °C -> raw -55 -> C9FF
    data = payload(1, 1, 1, b"")[:] + b"C9FF"
    reading = decode(data, contract)
    assert isinstance(reading, Reading)
    assert reading.values == {"temperature": -5.5}


def test_negative_temperature_profile_1_3(contract):
    reading = decode(payload(1, 3, 2, temp(-12.7) + hum(80)), contract)
    assert isinstance(reading, Reading)
    assert reading.values == {"temperature": -12.7, "humidity": 80}


def test_frame_split_into_many_reads(contract):
    parser = make_parser(contract)
    raw = frame(1, 3, 0x12345678, temp(23.5) + hum(47))
    events = []
    for i in range(len(raw)):
        events += parser.feed(raw[i : i + 1])
    assert len(frames(events)) == 1
    assert rejected(events) == []


def test_markers_split_across_reads(contract):
    parser = make_parser(contract)
    raw = frame(1, 1, 1, temp(1.0))
    assert parser.feed(raw[:1]) == []
    assert parser.feed(raw[1:-1]) == []
    assert len(frames(parser.feed(raw[-1:]))) == 1


def test_garbage_between_frames_is_ignored(contract):
    parser = make_parser(contract)
    raw = (
        b"\x00\xffnoise"
        + frame(1, 1, 1, temp(1.0))
        + b"ABC123 garbage \xd9\xea"
        + frame(1, 2, 2, hum(40))
        + b"\x9e"
    )
    events = parser.feed(raw)
    assert len(frames(events)) == 2
    assert rejected(events) == []


def test_lowercase_payload_is_invalid(contract):
    raw = START + payload(1, 3, 1, temp(20) + hum(50)).lower() + END
    events = make_parser(contract).feed(raw)
    result = decode(frames(events)[0].payload, contract)
    assert isinstance(result, InvalidPayload)
    assert "0-9A-F" in result.reason


def test_odd_length_is_invalid(contract):
    result = decode(payload(1, 1, 1, temp(20)) + b"A", contract)
    assert isinstance(result, InvalidPayload)
    assert "odd" in result.reason


def test_wrong_length_for_profile_is_invalid(contract):
    # Profile 1/3 expects temperature + humidity; humidity missing.
    result = decode(payload(1, 3, 1, temp(20)), contract)
    assert isinstance(result, InvalidPayload)
    assert "expects 15" in result.reason
    # Too long as well.
    result = decode(payload(1, 1, 1, temp(20) + b"\x00"), contract)
    assert isinstance(result, InvalidPayload)


def test_shorter_than_header_is_invalid(contract):
    result = decode(b"0100", contract)
    assert isinstance(result, InvalidPayload)


def test_missing_end_marker_then_new_frame(contract):
    parser = make_parser(contract)
    good = frame(1, 1, 5, temp(3.0))
    broken = START + payload(1, 1, 4, temp(2.0))  # no end marker
    events = parser.feed(broken + good)
    assert len(rejected(events)) == 1
    assert "new start marker" in rejected(events)[0].reason
    assert len(frames(events)) == 1
    reading = decode(frames(events)[0].payload, contract)
    assert isinstance(reading, Reading)
    assert reading.identity.serial == 5


def test_new_start_marker_in_the_middle_of_a_frame(contract):
    parser = make_parser(contract)
    good_payload = payload(1, 2, 9, hum(33))
    raw = START + b"0100000003" + START + good_payload + END
    events = parser.feed(raw)
    assert len(rejected(events)) == 1
    assert frames(events) == [Frame(good_payload)]


def test_too_long_frame_is_rejected_and_parser_resyncs(contract):
    parser = make_parser(contract)
    limit = contract.framing.max_payload_chars
    too_long = START + b"A" * (limit + 10) + END
    good = frame(1, 1, 1, temp(4.0))
    events = []
    # Feed in chunks to exercise rejection before the end marker arrives.
    data = too_long + good
    for i in range(0, len(data), 7):
        events += parser.feed(data[i : i + 7])
    assert len(rejected(events)) == 1
    assert "longer than" in rejected(events)[0].reason
    assert len(frames(events)) == 1


def test_too_long_frame_in_one_read(contract):
    parser = make_parser(contract)
    limit = contract.framing.max_payload_chars
    events = parser.feed(START + b"A" * (limit + 2) + END + frame(1, 1, 1, temp(4.0)))
    assert len(rejected(events)) == 1
    assert len(frames(events)) == 1


def test_frame_at_exact_limit_is_accepted():
    parser = FrameParser(START, END, 10)
    assert parser.feed(START + b"A" * 10 + END) == [Frame(b"A" * 10)]
    parser = FrameParser(START, END, 10)
    events = parser.feed(START + b"A" * 12 + END)
    assert len(rejected(events)) == 1
