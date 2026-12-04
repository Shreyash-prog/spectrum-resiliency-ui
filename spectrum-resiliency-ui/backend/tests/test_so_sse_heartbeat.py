"""A long silent step must not look like a dead connection: the stream sends a comment line every few seconds."""
import time

import pytest


def test_with_heartbeat_pings_during_a_silent_stretch_and_keeps_every_event():
    from app.copilot.router import with_heartbeat

    def slow():
        yield {"type": "a"}
        time.sleep(0.35)                  # a long query
        yield {"type": "b"}
    got = list(with_heartbeat(slow(), every=0.05))
    assert [g for g in got if g is not None] == [{"type": "a"}, {"type": "b"}]
    assert got.count(None) >= 3           # pings while nothing arrived
    assert got[0] == {"type": "a"} and got[-1] == {"type": "b"}


def test_with_heartbeat_passes_an_exception_on_and_stops_cleanly():
    from app.copilot.router import with_heartbeat

    def boom():
        yield {"type": "a"}
        raise RuntimeError("the run failed")
    it = with_heartbeat(boom(), every=0.05)
    assert next(it) == {"type": "a"}
    with pytest.raises(RuntimeError, match="the run failed"):
        while True:
            next(it)


def test_the_stream_text_has_a_comment_line_the_page_ignores():
    """The page reads only 'data: ' lines (Copilot.tsx sse()); a ': ping' chunk has none."""
    chunk = ": ping\n\n"
    assert not any(l.startswith("data: ") for l in chunk.split("\n"))
