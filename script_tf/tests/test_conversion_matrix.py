"""Cross-brand audit of all five local examples, not controller validation."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.converter import Converter
from core.registry import BrandRegistry
from core.ir import WaitTimeAction
from scripts.check_conversion_matrix import audit, SAMPLES
from ui import app as ui


def test_all_25_example_routes_have_drafts_or_unchanged_without_unexpected_errors():
    result = audit()
    assert len(result["routes"]) == 25
    for row in result["routes"]:
        same = row['source'] == row['target']
        assert row["ui"] == ('unchanged' if same else 'draft'), row
        assert row["strict"] != "unexpected_exception", row
        assert not row.get("zero_motion_speed"), row
        assert row["export_blocked"] is (not same), row
        if same:
            assert row['report'] == '無修改'
        else:
            count = {'KUKA': 5, 'YASKAWA': 10}.get(row['source'], 13)
            assert f"草稿｜{count}/" in row["ui_status"], row
        assert all("<<<" not in line and "PREVIEW_ONLY" not in line for line in row["target_lines"])


@pytest.mark.parametrize("target", list(SAMPLES))
def test_kuka_sample_previews_wait_and_reports_each_motion_and_initialization(target):
    r = BrandRegistry()
    r.load_all()
    sample = Path(__file__).resolve().parents[2] / "examples/KUKA/kuka_sample.src"
    text = sample.read_text(encoding="utf-8")
    p = Converter(r).code_preview(text, "KUKA", target)
    if target == 'KUKA':
        assert p.code == text and p.report() == '無修改'
        output, report, status = ui.do_convert(text, 'KUKA', target)
        assert output == text and report == status == '無修改'
        return
    assert len(p.operations) == 6 and p.displayed_count == 5
    report = p.report()
    for line in (10, 14, 18, 21, 27):
        assert f"L{line} → {target} " in report
    assert ".DAT" in report and "人工確認" in report
    assert [op.kind for op in p.operations] == ["unsupported", "joint", "joint", "linear", "wait_time", "joint"]
    output, report, status = ui.do_convert(text, "KUKA", target)
    assert output == p.code and "程式碼草稿｜5/6 條｜不可部署" in status
    assert ui.export_script(output, target) is None


def test_fanuc_to_kuka_does_not_truncate_fractional_linear_speed():
    r = BrandRegistry()
    r.load_all()
    result = Converter(r).convert("L P[2] 500mm/sec FINE", "FANUC", "KUKA")
    assert result.is_preview and "$VEL.CP = 0.50 ; 500 mm/s → 0.50 m/s" in result.target_script
    assert result.ir_program.actions[0].velocity == 500


def test_fractional_joint_percentage_is_preserved():
    r = BrandRegistry()
    r.load_all()
    result = Converter(r).convert("J P[2] 12.5% FINE", "FANUC", "KUKA")
    assert result.is_preview and "來源 12.5% FINE" in result.target_script
    assert result.ir_program.actions[0].velocity_percent == 12.5


@pytest.mark.parametrize("source", list(SAMPLES))
@pytest.mark.parametrize("target", list(SAMPLES))
def test_complete_wait_only_native_round_trip_for_all_25_pairs(source, target):
    r = BrandRegistry()
    r.load_all()
    converter = Converter(r)
    sources = {"FANUC": "WAIT 0.5(sec)", "ABB": "WaitTime 0.5;", "KUKA": "WAIT SEC 0.5", "RUBY": "DELAY 500"}
    sources["YASKAWA"] = converter.convert("DELAY 500", "RUBY", "YASKAWA").target_script
    result = converter.convert(sources[source], source, target)
    assert result.success
    if source == target:
        assert result.target_script == sources[source] and result.report() == '無修改'
        return
    parsed_back = r.get(target).parser.parse(result.target_script)
    assert [a.duration for a in parsed_back.actions if isinstance(a, WaitTimeAction)] == [500]
    assert len(result.records) == 1
    assert result.records[0].target_text.strip() in result.target_script.splitlines() or result.records[0].target_text in result.target_script.splitlines()
