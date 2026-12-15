"""Yaskawa source-only preview never weakens strict native conversion."""
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.converter import ConversionBlocked, Converter
from core.ir import BlendMode, CommentAction, MoveAction, SetIOAction, WaitIOAction
from core.preview import format_source_lines
from core.registry import BrandRegistry

SAMPLE = (Path(__file__).resolve().parents[2] / "examples/YASKAWA/yaskawa_sample.JBI").read_text(encoding="utf-8")
TARGETS = ("FANUC", "ABB", "KUKA", "RUBY")
MOVE_LINES = (33, 34, 35, 41, 42, 43, 47, 48)


@pytest.fixture
def registry():
    r = BrandRegistry()
    r.load_all()
    return r


@pytest.mark.parametrize("target", TARGETS)
def test_strict_still_blocks_before_unit_conversion_or_emitter(registry, target):
    converter = Converter(registry)
    emitter = Mock()
    registry.get(target).emitter = emitter
    converter._convert_units = Mock(side_effect=AssertionError("must not convert preview units"))
    with pytest.raises(ConversionBlocked) as error:
        converter.convert(SAMPLE, "YASKAWA", target)
    assert "No target code generated" in str(error.value)
    assert error.value.preview.missing
    assert not hasattr(error.value.preview, "target_script")
    emitter.emit.assert_not_called()
    converter._convert_units.assert_not_called()


@pytest.mark.parametrize("target", TARGETS)
def test_preview_retains_eight_moves_two_timers_and_raw_speed(registry, target):
    emitter = Mock()
    registry.get(target).emitter = emitter
    preview = Converter(registry).preview(SAMPLE, "YASKAWA", target)
    assert [s.command for s in preview.steps] == [
        "MOVJ", "MOVL", "MOVL", "TIMER", "MOVL", "MOVJ", "MOVL", "TIMER", "MOVL", "MOVJ"
    ]
    moves = [s for s in preview.steps if s.command != "TIMER"]
    assert tuple(s.source_line for s in moves) == MOVE_LINES
    assert [s.point for s in moves] == ["C00000", "C00001", "C00002", "C00003", "C00004", "C00005", "C00006", "C00000"]
    assert [s.source_context.speed_text for s in moves] == [
        "VJ=50.00", "V=500.0", "V=200.0", "V=300.0", "VJ=80.00", "V=200.0", "V=500.0", "VJ=50.00"
    ]
    assert [s.duration_ms for s in preview.steps if s.command == "TIMER"] == [500, 300]
    for step in preview.steps:
        assert step.source_text == SAMPLE.splitlines()[step.source_line - 1]
    assert "8 個運動、2 筆等待" in preview.report()
    assert "不能匯出" in preview.report()
    emitter.emit.assert_not_called()


@pytest.mark.parametrize("target", TARGETS)
def test_identical_missing_items_group_all_affected_lines(registry, target):
    preview = Converter(registry).preview(SAMPLE, "YASKAWA", target)
    tool = [m for m in preview.missing if m.field == "tool"]
    assert len(tool) == 1 and tool[0].source_lines == MOVE_LINES
    assert "來源 TOOL 0" in tool[0].description
    for field in ("target_geometry", "frame", "configuration", "blend"):
        item = [m for m in preview.missing if m.field == field]
        assert len(item) == 1 and item[0].source_lines == MOVE_LINES
    speeds = [m for m in preview.missing if m.field == "speed"]
    assert len(speeds) == 2  # VJ percent and unresolved V have separate requirements.
    assert any("速度單位待確認" in item.description for item in speeds)
    assert sorted(line for m in speeds for line in m.source_lines) == list(MOVE_LINES)
    report = preview.missing_report()
    assert report.count("工具映射：來源 TOOL 0") == 1
    assert "影響 L33–35、L41–43、L47–48" in report
    assert "BASE/RECTAN" in report and "FRAME BASE" in report


def test_source_context_is_not_a_target_parameter_allowlist(registry):
    p = registry.get("YASKAWA").parser.parse(SAMPLE)
    moves = [a for a in p.actions if isinstance(a, MoveAction)]
    assert all(a.source_motion_params == {} for a in moves)
    assert all(a.blend_mode == BlendMode.UNKNOWN for a in moves)
    assert all(a.source_context.blend is None for a in moves)
    assert all(a.source_context.tool == "0" for a in moves)
    assert all(a.source_context.coordinate_system == "BASE" for a in moves)
    assert all(a.source_context.representation == "RECTAN" for a in moves)
    assert all(a.source_context.configuration == ",".join(["0"] * 24) for a in moves)
    assert not any(isinstance(a, (SetIOAction, WaitIOAction)) for a in p.actions)
    comments = [a for a in p.actions if isinstance(a, CommentAction)]
    assert any("DOUT" in a.text for a in comments) and any("WAIT IN#" in a.text for a in comments)


def test_different_tool_and_rconf_contexts_are_not_merged(registry):
    fixture = (Path(__file__).parent / "fixtures/yaskawa/base_cartesian.JBI").read_text(encoding="utf-8")
    p = Converter(registry).preview(fixture, "YASKAWA", "FANUC")
    tools = [m for m in p.missing if m.field == "tool"]
    configurations = [m for m in p.missing if m.field == "configuration"]
    assert len(tools) == len(configurations) == 2
    assert tools[0].source_lines == (20, 23) and tools[1].source_lines == (22,)
    assert "TOOL 2" in tools[0].description and "TOOL 3" in tools[1].description


@pytest.mark.parametrize("lines,expected", [
    ((), ""), ((3,), "L3"), ((3, 4), "L3–4"), ((4, 3, 3, 8), "L3–4、L8"),
    (MOVE_LINES, "L33–35、L41–43、L47–48"),
])
def test_source_line_compression(lines, expected):
    assert format_source_lines(lines) == expected


@pytest.mark.parametrize("milliseconds", [1000, 500, 300])
def test_wait_only_native_conversion_remains_bidirectional(registry, milliseconds):
    converter = Converter(registry)
    jbi = converter.convert(f"DELAY {milliseconds}", "RUBY", "YASKAWA")
    assert jbi.success and "TIMER T=" in jbi.target_script
    ruby = converter.convert(jbi.target_script, "YASKAWA", "RUBY")
    assert ruby.success and ruby.target_script.strip() == f"DELAY  {milliseconds}"
    assert ruby.ir_program.actions[0].duration == milliseconds
    assert not ruby.preview_reasons
