"""BL-010 T09: the incremental Pilot parser emits the existing computer-use Step."""

import json

import pytest

from dodaios.cu.direct import ACTIONS, Step
from dodaios.cu.pilot import MAX_LINE, MAX_OBSERVATIONS, PilotProtocolError, PilotStream


def line(**fields) -> bytes:
    return (json.dumps(fields, ensure_ascii=False) + "\n").encode()


def test_fragmentation_at_every_byte_yields_the_same_step():
    data = line(action="type", text="Olá")
    for index in range(len(data)):
        stream = PilotStream()
        assert stream.feed(data[:index]) == []
        assert stream.feed(data[index:]) == [Step(action="type", text="Olá")]


def test_steps_are_the_existing_computer_use_steps():
    stream = PilotStream()
    assert stream.feed(line(action="screenshot") + line(action="click", x=10, y=20)) == [
        Step(action="screenshot"),
        Step(action="click", x=10, y=20),
    ]


def test_a_mutation_discards_the_rest_of_the_stream():
    stream = PilotStream()
    data = line(action="wait", seconds=0.5) + line(action="click", x=1, y=2)
    data += line(action="type", text="stale plan")
    assert [s.action for s in stream.feed(data)] == ["wait", "click"]
    assert stream.mutated
    assert stream.feed(line(action="key", keys="enter")) == []
    assert stream.feed(b"not even json\n") == []
    stream.finish()


@pytest.mark.parametrize(
    "data",
    [
        b'{"action":"shell"}\n',
        b'{"action":"click","action":"wait"}\n',
        b'{"action":"click","x":1,"y":2,"then":"rm"}\n',
        b'{"action":"wait","seconds":NaN}\n',
        b'{"action":"key","keys":"notakey"}\n',
        b'{"action":"click"}\n',
        b'["click"]\n',
        b"\xff\n",
        b"```json\n",
        b"\n",
    ],
)
def test_an_invalid_line_is_terminal_and_acts_on_nothing(data):
    stream = PilotStream()
    with pytest.raises(PilotProtocolError) as error:
        stream.feed(line(action="screenshot") + data)
    assert b"shell" not in str(error.value).encode()
    with pytest.raises(PilotProtocolError):
        stream.feed(line(action="screenshot"))


def test_bounds_and_truncated_end():
    stream = PilotStream()
    with pytest.raises(PilotProtocolError):
        stream.feed(b"x" * (MAX_LINE + 1))
    stream = PilotStream()
    assert stream.feed(line(action="screenshot")[:-1]) == []
    with pytest.raises(PilotProtocolError):
        stream.finish()
    stream = PilotStream()
    assert len(stream.feed(line(action="screenshot") * MAX_OBSERVATIONS)) == MAX_OBSERVATIONS
    with pytest.raises(PilotProtocolError):
        stream.feed(line(action="screenshot"))


def test_finish_line_ends_the_stream():
    stream = PilotStream()
    assert stream.feed(line(action="finish")) == []
    assert stream.finished
    with pytest.raises(PilotProtocolError):
        stream.feed(line(action="screenshot"))
    stream.finish()


def test_the_owner_can_only_narrow_the_allowlist():
    stream = PilotStream(allowed=frozenset({"screenshot", "click"}))
    with pytest.raises(PilotProtocolError):
        stream.feed(line(action="type", text="x"))
    with pytest.raises(ValueError):
        PilotStream(allowed=frozenset({"click", "shell"}))
    assert PilotStream(allowed=frozenset(ACTIONS)).feed(line(action="wait")) == [
        Step(action="wait", seconds=1.0)
    ]
