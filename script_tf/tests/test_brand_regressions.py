"""Synthetic cases REG-KUKA-001 and REG-RUBY-001 from PROJECT_HANDOFF.md."""
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.converter import Converter
from core.ir import MotionType, MoveAction
from core.registry import BrandRegistry


@pytest.fixture
def registry():
    r = BrandRegistry()
    r.load_all()
    return r


def test_kuka_ptp_space_before_percent(registry):
    p = registry.get("KUKA").parser.parse("PTP P1 Vel=50 % C_PTP")
    assert isinstance(p.actions[0], MoveAction)
    assert p.actions[0].motion_type == MotionType.JOINT
    assert p.actions[0].velocity_percent == 50


@pytest.mark.parametrize("script", [
    "LIN P2 Vel=2 m/s C_DIS",
    "PTP P1 Vel=50 % C_PTP\nLIN P2 Vel=2 m/s C_DIS",
])
def test_kuka_missing_dat_and_taught_points_are_preview(registry, script):
    converter = Converter(registry)
    with pytest.raises(ValueError, match="No target code generated") as error:
        converter.convert(script, "KUKA", "FANUC")
    r = converter.code_preview(script, "KUKA", "FANUC")
    assert all('<速度>' in row or row.startswith('! L') and 'TODO_APPROXIMATION' in row
               for row in r.code.splitlines())
    report = str(error.value) + r.report()
    for line in range(1, len(script.splitlines()) + 1):
        assert f"L{line} " in report
    for missing in (".DAT", "目標教點", "工具", "座標系", "過渡"):
        assert missing in report


def test_ruby_reports_all_blockers_before_emitting(registry):
    emitter = Mock()
    registry.get("FANUC").emitter = emitter
    script = "SET O1=ON\nMOVE_CIRCLE P1 P2 THETA=120 CONT=20\nSET O2=OFF\nMOVE_LINE P3 CONT=10"
    with pytest.raises(ValueError) as error:
        Converter(registry).convert(script, "RUBY", "FANUC")
    report = str(error.value)
    for line, reason in ((1, "O1"), (2, "THETA=120"), (2, "CONT=20"), (3, "O2"), (4, "CONT=10")):
        assert any(f"L{line} " in row and reason in row for row in report.splitlines())
    assert "No target code generated" in report
    emitter.emit.assert_not_called()


@pytest.mark.parametrize("script,reason", [
    ("SET O1=ON", "O1"), ("SET O2=OFF", "O2"),
    ("MOVE_CIRCLE P1 P2 THETA=90", "THETA=90"),
    ("MOVE_LINE P3 CONT=20", "CONT=20"),
])
def test_each_unmapped_ruby_feature_still_blocks(registry, script, reason):
    with pytest.raises(ValueError, match=reason) as error:
        Converter(registry).convert(script, "RUBY", "FANUC")
    assert "L1 " in str(error.value)


def test_fanuc_abb_route_has_its_own_stop_mapping_preview(registry):
    r = Converter(registry).convert("L P[2] 200mm/sec FINE", "FANUC", "ABB")
    assert r.is_preview and not r.success
    assert '<區域>' in r.target_script and 'C_DIS' not in r.target_script
