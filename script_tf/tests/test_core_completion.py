"""Core completion must reflect converted actions, independent of export policy."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.converter import Converter
from core.registry import BrandRegistry
from ui import app as ui

KUKA = ROOT / "tests/fixtures/robodk" / "KUKA_KR10_R1420"


@pytest.fixture
def converter():
    registry = BrandRegistry()
    registry.load_all()
    return Converter(registry)


def test_original_p05_is_reviewable_not_completed(converter):
    path = KUKA / "P05.src"
    original = path.read_bytes()
    text = original.decode("utf8")
    result = converter.convert(text, "KUKA", "ABB")
    assert not any(line.strip().startswith("Move") for line in result.target_script.splitlines())
    lin = [r for r in result.records if r.source_text.strip().startswith("LIN ")]
    assert [r.source_line for r in lin] == [65, 73, 81]
    for record in lin:
        assert record.status == "warning"
        assert record.source_text in record.target_text
        assert f"第 {record.source_line} 行" in result.report()
        assert record.explanation
    assert result.is_preview and not result.success
    assert "成功：0\n" in result.report()
    assert "預覽" in result.report()
    assert path.read_bytes() == original


def test_export_stays_blocked_and_original_download_is_exact():
    path = KUKA / "P05.src"
    original = path.read_bytes()
    text = original.decode("utf8")
    try:
        draft, report, _ = ui.do_convert(text, "KUKA", "ABB")
        assert draft and "L65" in report
        assert ui.export_script(draft, "ABB") is None
        same, report, _ = ui.do_convert(text, "KUKA", "KUKA",
                                        dict(text=text, bytes=original, name=path.name))
        assert same == text and report == "無修改"
        assert Path(ui.download_original(same, "KUKA")).read_bytes() == original
        assert path.read_bytes() == original
    finally:
        ui.clear_conversion()


def test_same_brand_bypasses_unparsed_motion(converter):
    original = (KUKA / "P05.src").read_bytes()
    result = converter.convert(original.decode("utf8"), "KUKA", "KUKA")
    assert result.success and not result.is_preview
    assert result.target_script.encode("utf8") == original


def test_p04_wait_only_body(converter):
    # Full SRC has an additional PTP $AXIS_ACT. Only these lines are pure waits.
    lines = (KUKA / "P04.src").read_text(encoding="utf8").splitlines()
    result = converter.convert("\n".join(lines[44:47]), "KUKA", "ABB")
    assert result.success and not result.is_preview
    assert [r.target_text.strip() for r in result.records] == [
        "WaitTime 0.5;", "WaitTime 1.0;", "WaitTime 2.0;"]
    assert "成功：3\n" in result.report()


@pytest.mark.parametrize("target", ["ABB", "FANUC"])
def test_partial_motion_retains_real_wait(converter, target):
    result = converter.convert("; comment\nLIN XP9 C_DIS\nWAIT SEC 1", "KUKA", target)
    assert result.is_preview and not result.success
    assert result.records[1].status == "warning"
    assert result.records[2].status == "ok"
    assert "成功：1\n" in result.report()


def test_blocked_motion_still_raises(converter):
    with pytest.raises(ValueError, match="No target code generated"):
        converter.convert("LIN XP9 Vel=2.0 m/s", "KUKA", "ABB")


def test_comment_with_motion_and_todo_is_not_a_failed_action(converter):
    result = converter.convert("; TODO LIN XP3 C_DIS\nWAIT SEC 2", "KUKA", "ABB")
    assert result.success and not result.is_preview
    assert "成功：1\n" in result.report()


def test_emitted_comment_cannot_complete_a_motion(converter, monkeypatch):
    emitter = converter.registry.get("ABB").emitter
    monkeypatch.setattr(emitter, "emit", lambda program:
                        "MODULE MAIN\n    PROC main()\n        ! skipped\n    ENDPROC\nENDMODULE")
    result = converter.convert("L P[2] 500mm/sec FINE", "FANUC", "ABB")
    assert result.is_preview and not result.success
    assert result.records[0].status != "ok"
