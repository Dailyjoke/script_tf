"""Workspace regressions for the optional KUKA data file."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ui import app as ui

BASE = ROOT / "tests/fixtures/robodk/KUKA_KR10_R1420"


@pytest.fixture(autouse=True)
def clean():
    ui.clear_conversion()
    yield
    ui.clear_conversion()


def convert(stem="P05", target="ABB", dat="P05"):
    src, brand, original = ui.on_file_upload_for_ui(str(BASE / (stem+".src")))
    attachment = str(BASE / (dat+".dat")) if dat else None
    binding = ui.bind_dat(attachment, src, brand, target)[-1] if attachment else None
    output, report, status, *_ = ui.convert_workspace(
        src, brand, target, original, ui.V_UNKNOWN, ui.V_UNKNOWN, attachment, binding)
    return output["value"], report, status


@pytest.mark.parametrize("target", ["ABB", "FANUC", "YASKAWA"])
@pytest.mark.parametrize("stem", ["KR-10-R1420_P03", "P04", "P05"])
def test_pair_routes(stem, target):
    code, report, status = convert(stem, target, stem)
    assert code and "草稿" in status
    assert stem+".src" in report and stem+".dat" in report
    assert "SRC L6" in report and "DAT L6" in report
    if stem == "P04":
        assert all(f"L{n}" in report for n in (45,46,47))
        assert all(x in report for x in ("0.500", "1.000", "2.000"))
        assert "<點:" not in code
    else:
        assert all(f"<點:XP{i}>" in code for i in range(1,6))
        assert "DAT L14" in report and "L65" in report
        if stem == "P05":
            assert all(f"{v} mm/s" in report for v in (100,250,500))
        else:
            assert "L75" in report
    check = ui.check_target_for_ui(code, target)
    assert check[3] is None and report in check[0]
    assert ui.export_template(code,target,None) is None
    assert ui.export_script(code,target) is None


def test_missing_mismatch_and_recovery():
    old = convert()[0]
    code, report, _ = convert(dat="P04")
    assert not code and "DEFDAT P04" in report and "P05.src" in report and "P04.dat" in report
    assert ui._document is None and ui.download_draft(old,"ABB") is None
    code, report, _ = convert(dat=None)
    assert "未提供" in report and "P05.dat" not in report and "<點:XP3>" not in code
    assert convert()[0] == old


def test_same_brand_original():
    code, report, _ = convert(target="KUKA")
    assert "無修改" in report
    p = Path(ui.download_original(code,"KUKA"))
    assert p.name == "P05.src" and p.read_bytes() == (BASE/p.name).read_bytes()


def test_dat_reset_drops_diff_and_check():
    code = convert()[0]
    line = next(i for i,s in enumerate(code.splitlines(),1) if "MoveL " in s)
    assert ui.chat_respond(f"在第 {line} 行後加等待 1 秒",[],code,"ABB")[3]
    cleared = ui.invalidate_dat()
    assert not cleared[0]["value"] and not cleared[7]["visible"] and cleared[9] is None
    assert ui._last_action is None and ui._document is None
    assert ui.download_draft(code,"ABB") is None
    code = ui.do_convert("WAIT SEC 1","KUKA","ABB")[0]
    token = ui.check_target_for_ui(code,"ABB")[3]
    assert token
    ui.invalidate_dat()
    assert ui.export_template(code,"ABB",token) is None
    assert ui.export_script(code,"ABB") is None


def test_hidden_dat_is_ignored():
    args = ("WAIT 1(sec)", "FANUC", "ABB")
    assert ui.do_convert(*args,dat_file="missing.dat") == ui.do_convert(*args)


def test_paired_strict_path_uses_dat(tmp_path,monkeypatch):
    dat = tmp_path / "Only.dat"
    dat.write_text("DEFDAT Only\nENDDAT",encoding="utf8")
    seen = []
    convert_native = ui.assistant.converter.convert
    def track(*args, **kwargs):
        seen.append(kwargs.get("dat_text"))
        return convert_native(*args,**kwargs)
    monkeypatch.setattr(ui.assistant.converter, "convert", track)
    ui.do_convert("DEF Only()\nWAIT SEC 1\nEND","KUKA","ABB",dat_file=str(dat))
    assert seen == [dat.read_bytes().decode("utf8")]


def test_duplicate_diagnostic(tmp_path):
    dat = tmp_path / "bad.dat"
    data = (BASE/"P05.dat").read_text(encoding="utf8")
    dat.write_text(data.replace("ENDDAT", data.splitlines()[13]+"\nENDDAT"),encoding="utf8")
    code, report, _ = ui.do_convert((BASE/"P05.src").read_text(),"KUKA","ABB",dat_file=str(dat))
    assert not code and "bad.dat" in report and "XP3" in report and "重複" in report


@pytest.mark.parametrize("change", ["editor", "target", "dat", "cleared"])
def test_stale_upload_cannot_be_reused(change):
    source, brand, original = ui.on_file_upload_for_ui(str(BASE / "P05.src"))
    dat = str(BASE / "P05.dat")
    target = "ABB"
    binding = ui.bind_dat(dat, source, brand, target)[-1]
    if change == "editor":
        source += "\n; new revision"
    if change == "target":
        target = "FANUC"
    if change == "dat":
        dat = str(BASE / "P04.dat")
    if change == "cleared":
        binding = None
    output, report, *_ = ui.convert_workspace(source, brand, target, original, None, None, dat, binding)
    assert not output["value"] and "重新上傳 DAT" in report
    assert ui._document is None


def test_attachment_events_can_cancel_pending_checks():
    ui.build_ui().validate_queue_settings()
