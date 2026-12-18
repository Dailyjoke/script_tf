"""Real sample plus explicitly synthetic KRL snippets; no controller teaching data."""
from pathlib import Path
from unittest.mock import Mock

import pytest

from core.converter import Converter
from core.ir import BlendMode, MotionType, MoveAction, RawAction
from core.registry import BrandRegistry


@pytest.fixture
def registry():
    result = BrandRegistry()
    result.load_all()
    return result


def test_real_sample_four_motions_are_parsed_without_inventing_dat(registry):
    text = (Path(__file__).resolve().parents[2] / "examples/KUKA/kuka_sample.src").read_text(encoding="utf-8")
    program = registry.get("KUKA").parser.parse(text)
    motions = [a for a in program.actions if isinstance(a, MoveAction)]
    assert [(a.source_line, a.target.name, a.motion_type) for a in motions] == [
        (14, "XHOME", MotionType.JOINT), (18, "XP1", MotionType.JOINT),
        (21, "XP2", MotionType.LINEAR), (27, "XHOME", MotionType.JOINT),
    ]
    assert [a.velocity_percent for a in motions] == [100, 50, None, 100]
    assert [a.velocity for a in motions] == [None, None, 2000, None]
    assert [a.source_context.motion_data for a in motions] == ["DEFAULT", "PDAT1", "LDAT1", "DEFAULT"]
    assert [a.source_context.tool for a in motions] == ["unspecified", "1", "1", "unspecified"]
    assert [a.source_context.frame for a in motions] == ["unspecified", "0", "0", "unspecified"]
    assert [a.source_context.speed_text for a in motions] == ["Vel=100 %", "Vel=50 %", "Vel=2.0 m/s", "Vel=100 %"]
    for a in motions:
        assert a.source_text == text.splitlines()[a.source_line - 1]
        assert a.target.cartesian is None and a.target.joint is None
        assert a.blend_mode == BlendMode.UNKNOWN
    assert any(isinstance(a, RawAction) and a.source_line == 10 and "BAS" in a.source_text for a in program.actions)
    preview = Converter(registry).code_preview(text, "KUKA", "FANUC")
    assert preview.displayed_count == 5
    assert "! Wait for 1 second\nWAIT 1(sec) ;" in preview.code
    for line in (14, 18, 21, 27):
        row = next(i for i in preview.instructions if i.operation.source_line == line)
        assert row.code is not None and '<點:' in row.code and row.status == '待映射'
        assert any("已解析運動" in missing for missing in row.missing)
        assert not any("未解析：" in missing for missing in row.missing)
    assert "BAS (#INITMOV, 0 )" in preview.report()


@pytest.mark.parametrize("speed,expected", [("2.0", 2000), ("0.5", 500), ("1.001", 1001)])
def test_lin_enters_ir_in_mm_per_second(registry, speed, expected):
    raw = f"LIN XP2 Vel={speed} m/s ; keep"
    move = registry.get("KUKA").parser.parse(raw).actions[0]
    assert move.velocity == expected
    assert move.velocity_percent is None
    assert move.source_context.speed_text == f"Vel={speed} m/s"
    assert move.source_text == raw


@pytest.mark.parametrize("target", ["FANUC", "ABB", "YASKAWA"])
@pytest.mark.parametrize("speed,expected", [("2.0", 2000), ("0.5", 500)])
def test_kuka_lin_single_conversion_and_unmapped_draft(registry, target, speed, expected):
    source = f"PTP XP1 Vel=50 %\nLIN XP2 Vel={speed} m/s"
    converter = Converter(registry)
    draft = converter.code_preview(source, "KUKA", target)
    joint, linear = draft.instructions
    assert joint.status == linear.status == "待映射"
    operand = f"v{expected:g}" if target == "ABB" else "<速度>"
    assert operand in linear.code and "<點:XP2>" in linear.code
    if target == "ABB":
        assert f"MoveL <點:XP2>,{operand},<區域>,<工具>" in linear.code
    assert f"Vel={speed} m/s（來源線速度 {expected} mm/s）" in draft.report()
    assert "Vel=50 %" in draft.report()
    assert "來源線速度" not in " ".join(joint.missing)
    with pytest.raises(ValueError, match=r"\.DAT"):
        converter.convert(source, "KUKA", target)

    # Strict conversion blocks before this stage. Exercise it independently
    # without fabricating the missing teaching data or bypassing the gate.
    kuka = registry.get("KUKA")
    program = kuka.parser.parse(source)
    converter._convert_units(program, kuka.definition, registry.get(target).definition)
    ptp, lin = program.actions
    assert (ptp.velocity, ptp.velocity_percent) == (None, 50)
    assert (lin.velocity, lin.velocity_percent) == (expected, None)


@pytest.mark.parametrize("target", ["FANUC", "ABB", "RUBY", "YASKAWA"])
def test_synthetic_parsed_motion_does_not_reach_emitter_without_mappings(registry, target):
    emitter = Mock()
    registry.get(target).emitter = emitter
    with pytest.raises(ValueError, match=r"\.DAT"):
        Converter(registry).convert("PTP syntheticPoint Vel=12.5 % PDAT_TEST Tool[2] Base[3]", "KUKA", target)
    emitter.emit.assert_not_called()


@pytest.mark.parametrize("tail", ["Vel=fast %", "Vel=50 % UNKNOWN", "Vel=50 % Tool[1] Tool[2]", "Vel=50 m/s"])
def test_synthetic_unknown_syntax_is_distinct_from_missing_mapping(registry, tail):
    script = "PTP syntheticPoint " + tail
    assert isinstance(registry.get("KUKA").parser.parse(script).actions[0], RawAction)
    preview = Converter(registry).code_preview(script, "KUKA", "FANUC")
    assert preview.code == ""
    assert "未解析：" in preview.report()
