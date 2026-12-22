"""A tiny, dependency-free Server-Sent Events (SSE) frame parser.

Works over any iterator of decoded text lines (:func:`iter_sse_lines` makes them
of a response's text). Yields one :class:`SSEFrame` per event block. Enough of the SSE spec is
implemented for the Anthropic sessions stream: ``event:``, ``data:`` (possibly
multi-line, joined with ``\\n``), ``id:`` and ``retry:``; comment lines starting
with ``:`` are heartbeats, ignored unless the caller asks for them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Iterator, Optional


@dataclass
class SSEFrame:
    event: Optional[str]
    data: str
    id: Optional[str] = None
    retry: Optional[int] = None

    @property
    def is_heartbeat(self) -> bool:
        return not self.event and not self.data


def iter_sse_lines(chunks: Iterable[str]) -> Iterator[str]:
    """The lines of a stream of text, e.g. ``httpx.Response.iter_text()``. Not
    ``iter_lines()``: that also splits at characters such as U+2028 and U+0085,
    which the API sends as they are inside an event's JSON, and so cuts it up."""
    rest: list[str] = []  # the unfinished line, joined once: a picture makes one of many chunks
    for chunk in chunks:
        first, *more = chunk.split("\n")
        rest.append(first)
        if more:
            yield "".join(rest)
            yield from more[:-1]
            rest = more[-1:]
    if any(rest):
        yield "".join(rest)


def parse_sse(lines: Iterable[str], *, heartbeats: bool = False) -> Iterator[SSEFrame]:
    """Turn a stream of text lines into SSE frames. With ``heartbeats``, each
    comment line also comes through, as an empty frame (``is_heartbeat``). A
    frame that the stream's end cut short is dropped, as the SSE spec has it."""
    event: Optional[str] = None
    data: list[str] = []
    ident: Optional[str] = None
    retry: Optional[int] = None

    for raw in lines:
        line = raw.rstrip("\r")

        if line == "":
            # Dispatch the accumulated frame (blank line = frame boundary).
            if event is not None or data:
                yield SSEFrame(event=event, data="\n".join(data), id=ident, retry=retry)
            event, data, ident, retry = None, [], None, None
            continue

        if line.startswith(":"):
            # Comment / heartbeat line.
            if heartbeats:
                yield SSEFrame(event=None, data="")
            continue

        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]

        if field == "event":
            event = value
        elif field == "data":
            data.append(value)
        elif field == "id":
            ident = value
        elif field == "retry":
            try:
                retry = int(value)
            except ValueError:
                pass
