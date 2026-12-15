"""ABB named I/O remains symbolic until a reviewed target mapping exists."""
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.converter import Converter
from core.ir import (
    IODirection, SetIOAction, SetNamedDigitalOutputAction,
    WaitIOAction, WaitNamedDigitalInputAction,
)
from core.registry import BrandRegistry

SAMPLE = Path(__file__).resolve().parents[2] / "examples/ABB/abb_sample.mod"
TARGETS = ("FANUC", "YASKAWA", "KUKA", "RUBY")


@pytest.fixture
def registry():
    r = BrandRegistry()
    r.load_all()
    return r


@pytest.mark.parametrize("command,signal,value,action_type,direction", [
    ("SetDO", "doGripper", 1, SetNamedDigitalOutputAction, IODirection.OUTPUT),
    ("SetDO", "doGripper", 0, SetNamedDigitalOutputAction, IODirection.OUTPUT),
    ("WaitDI", "diGripped", 1, WaitNamedDigitalInputAction, IODirection.INPUT),
    ("WaitDI", "diGripped", 0, WaitNamedDigitalInputAction, IODirection.INPUT),
    ("SetDO", "do_12", 1, SetNamedDigitalOutputAction, IODirection.OUTPUT),
])
def test_named_io_keeps_name_direction_value_and_line(registry, command, signal, value, action_type, direction):
    text = f"  {command} {signal},{value}; ! synthetic"
    p = registry.get("ABB").parser.parse("! header\n\n" + text)
    a = p.actions[-1]
    assert isinstance(a, action_type)
    assert a.signal == signal and a.value is bool(value)
    assert a.direction == direction
    assert a.source_line == 3 and a.source_text == text
    assert not hasattr(a, "port")


def test_actual_sample_retains_all_three_io_actions(registry):
    text = SAMPLE.read_text(encoding="utf-8")
    p = registry.get("ABB").parser.parse(text)
    io = [a for a in p.actions if isinstance(a, (SetNamedDigitalOutputAction, WaitNamedDigitalInputAction))]
    assert [(a.signal, a.direction.value, a.value) for a in io] == [
        ("doGripper", "output", True), ("diGripped", "input", True), ("doGripper", "output", False)
    ]
    for a in io:
        assert text.splitlines()[a.source_line - 1] == a.source_text


@pytest.mark.parametrize("target", TARGETS)
def test_four_targets_report_all_unmapped_sample_io_before_emit(registry, target):
    text = SAMPLE.read_text(encoding="utf-8")
    emitter = Mock()
    registry.get(target).emitter = emitter
    with pytest.raises(ValueError) as error:
        Converter(registry).convert(text, "ABB", target)
    report = str(error.value)
    assert "int()" not in report and "invalid literal" not in report
    assert "No target code generated" in report
    expected = [("SetDO doGripper,1;", "doGripper（輸出）=1"),
                ("WaitDI diGripped,1;", "diGripped（輸入）=1"),
                ("SetDO doGripper,0;", "doGripper（輸出）=0")]
    rows = report.splitlines()
    for instruction, signal in expected:
        line = next(i for i, s in enumerate(text.splitlines(), 1) if s.strip() == instruction)
        assert any(f"L{line} " in row and signal in row and "目標 I/O 對照" in row
                   and f"ABB → {target}" in row and "工作站接線" in row for row in rows)
    assert sum("Unmapped named digital I/O" in row for row in rows) == 3
    emitter.emit.assert_not_called()


@pytest.mark.parametrize("command", ["SetDO doGripper,1;", "WaitDI diGripped,1;"])
@pytest.mark.parametrize("target", TARGETS)
def test_output_and_input_each_block_independently(registry, target, command):
    with pytest.raises(ValueError, match="Unmapped named digital I/O") as error:
        Converter(registry).convert(command, "ABB", target)
    assert "L1 " in str(error.value)


@pytest.mark.parametrize("brand,text,ports", [
    ("FANUC", "DO[3]=ON\nWAIT DI[4]=OFF", (3, 4)),
    ("KUKA", "$OUT[3]=TRUE\nWAIT FOR $IN[4]==FALSE", (3, 4)),
    ("RUBY", "IO OUT1[3]=ON\nWAITFOR IN1[4]==OFF", (103, 104)),
    ("ABB", "SetDO 3,1;\nWaitDI 4,0;", (3, 4)),
])
def test_numeric_io_keeps_integer_port_and_values(registry, brand, text, ports):
    p = registry.get(brand).parser.parse(text)
    assert [type(a) for a in p.actions] == [SetIOAction, WaitIOAction]
    assert [a.port for a in p.actions] == list(ports)
    assert all(type(a.port) is int for a in p.actions)
    assert [a.value for a in p.actions] == [True, False]


@pytest.mark.parametrize("text", [
    "SetDO doGripper,10;", "WaitDI diGripped,2;",
    "WaitDI diGripped,1; WaitTime 2;", "SetDO doGripper,B001;",
])
def test_unsupported_named_io_is_not_swallowed_by_call_pattern(registry, text):
    with pytest.raises(ValueError, match="ABB line 2: unsupported digital I/O syntax"):
        registry.get("ABB").parser.parse("! synthetic\n" + text)


def test_yaskawa_emitter_still_rejects_numeric_io(registry):
    with pytest.raises(ValueError, match="YASKAWA output does not support SetIOAction"):
        Converter(registry).convert("DO[3]=ON", "FANUC", "YASKAWA")
