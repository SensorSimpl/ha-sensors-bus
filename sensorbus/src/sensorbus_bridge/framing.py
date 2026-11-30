"""Stream parser: splits raw serial bytes into frame payloads.

Frame layout: ``[start marker][payload][end marker]``. Bytes outside frames are
garbage and silently skipped. Rejected frames (truncated by a new start marker,
or longer than the limit) are reported so they can be counted as invalid.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Frame:
    payload: bytes


@dataclass(frozen=True, slots=True)
class RejectedFrame:
    reason: str
    data: bytes  # what was collected of the payload (possibly cut to the limit)


FrameEvent = Frame | RejectedFrame


class FrameParser:
    def __init__(self, start: bytes, end: bytes, max_payload_chars: int) -> None:
        if not start or not end:
            raise ValueError("markers must not be empty")
        self._start = start
        self._end = end
        self._max = max_payload_chars
        self._buffer = bytearray()
        self._in_frame = False

    @property
    def in_frame(self) -> bool:
        return self._in_frame

    def reset(self) -> None:
        self._buffer.clear()
        self._in_frame = False

    def feed(self, data: bytes) -> list[FrameEvent]:
        self._buffer.extend(data)
        events: list[FrameEvent] = []
        buf = self._buffer
        while True:
            if not self._in_frame:
                index = buf.find(self._start)
                if index < 0:
                    # Keep a possible partial start marker at the end.
                    keep = len(self._start) - 1
                    if len(buf) > keep:
                        del buf[: len(buf) - keep]
                    break
                del buf[: index + len(self._start)]
                self._in_frame = True

            end_index = buf.find(self._end)
            start_index = buf.find(self._start)
            if start_index >= 0 and (end_index < 0 or start_index < end_index):
                events.append(
                    RejectedFrame("new start marker before end marker", bytes(buf[:start_index]))
                )
                del buf[:start_index]
                self._in_frame = False
                continue
            if end_index >= 0:
                payload = bytes(buf[:end_index])
                del buf[: end_index + len(self._end)]
                self._in_frame = False
                if len(payload) > self._max:
                    events.append(
                        RejectedFrame(
                            f"payload longer than {self._max} characters", payload[: self._max]
                        )
                    )
                else:
                    events.append(Frame(payload))
                continue
            # No end marker yet. Once even an end marker starting right now could
            # not make a frame within the limit, reject and resynchronise.
            if len(buf) >= self._max + len(self._end):
                events.append(
                    RejectedFrame(
                        f"payload longer than {self._max} characters", bytes(buf[: self._max])
                    )
                )
                keep = len(self._start) - 1
                del buf[: len(buf) - keep]
                self._in_frame = False
            break
        return events
