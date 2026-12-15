"""Web UI callbacks for the existing TIMER/comment-only Yaskawa emitter."""
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ui import app as ui


@pytest.fixture(autouse=True)
def isolate_assistant(monkeypatch):
    monkeypatch.setattr(ui.assistant, "current_result", None)
    monkeypatch.setattr(ui.assistant, "history", [])
    monkeypatch.setattr(ui, "_preview_active", False)
    monkeypatch.setattr(ui, "_export_snapshot", None)


def test_web_ui_delay_report_and_jbi_export(tmp_path, monkeypatch):
    monkeypatch.setattr(ui.tempfile, "mkdtemp", lambda: str(tmp_path))
    assert "YASKAWA" in ui.get_brand_choices(output_only=True)
    output, report, status = ui.do_convert("DELAY 1000", "RUBY", "YASKAWA")
    assert "轉換完成" in status
    result = ui.assistant.current_result
    record = result.records[0]
    assert record.source_line == 1 and record.source_text == "DELAY 1000"
    assert record.target_text.startswith("TIMER T=")
    assert Decimal(record.target_text.removeprefix("TIMER T=")) == 1
    assert record.target_text in output.splitlines()
    assert f"→ {record.target_text}" in report
    assert "第 1 行: DELAY 1000" in report
    exported = Path(ui.export_script(output, "YASKAWA"))
    assert exported.name == "converted_yaskawa.jbi"
    # Check bytes, not read_text(): Windows newline translation can hide CRCRLF.
    assert exported.read_bytes() == output.encode("utf-8")
    assert b"\r\r\n" not in exported.read_bytes()
    assert ui.registry.get("YASKAWA").parser.parse(output).actions[0].duration == 1000


def test_ascii_comment_and_timer_report_alignment():
    output, report, status = ui.do_convert("// synthetic wait\nDELAY 1000", "RUBY", "YASKAWA")
    assert "轉換完成" in status
    records = ui.assistant.current_result.records
    assert [(r.source_line, r.target_text) for r in records] == [
        (1, "'synthetic wait"), (2, "TIMER T=1.0")
    ]
    assert "第 2 行: DELAY 1000" in report
    assert "'synthetic wait" in output


@pytest.mark.parametrize("move", [
    "MOVE_JOINT P1",
    "MOVE_POINT P1 VEL=40 BASE=0 TOOL=1",
    "MOVE_LINE P2 VEL=20 BASE=0 TOOL=1",
    "MOVE_LINE TX=100 TY=200 TZ=300 TA=0 TB=0 TC=0 VEL=20",
])
def test_motion_without_target_teaching_context_keeps_draft_and_exports_nothing(move):
    output, report, status = ui.do_convert("DELAY 1000\n" + move, "RUBY", "YASKAWA")
    assert output.splitlines()[0] == "TIMER T=1" and len(output.splitlines()) == 2
    assert '<速度>' in output
    assert "程式碼草稿" in status
    assert "L2" in report and "目標教點" in report
    assert ui.export_script(output, "YASKAWA") is None


def test_unmapped_logical_io_and_motion_modifiers_still_block():
    output, report, status = ui.do_convert(
        "SET O1=ON\nMOVE_CIRCLE P1 P2 THETA=120 CONT=20\nSET O2=OFF", "RUBY", "YASKAWA"
    )
    assert output.splitlines() == ['DOUT OT#(<輸出:O1>) ON', 'DOUT OT#(<輸出:O2>) OFF'] and "程式碼草稿" in status
    for line, reason in [(1, "O1"), (2, "THETA=120"), (2, "CONT=20"), (3, "O2")]:
        assert f"L{line} →" in report and reason in report
    assert ui.export_script(output, "YASKAWA") is None


def test_jbi_upload_component_accepts_sample_and_detects_brand(tmp_path, monkeypatch):
    from gradio.data_classes import FileData
    from core.ir import MoveAction, WaitTimeAction

    monkeypatch.setattr(ui.assistant, "check_ollama", lambda: False)
    app = ui.build_ui()
    upload = next(block for block in app.blocks.values()
                  if isinstance(block, ui.gr.File) and block.label == "上傳檔案")
    original = Path(__file__).resolve().parents[2] / "examples/YASKAWA/yaskawa_sample.JBI"
    for extension in (".JBI", ".jbi"):
        sample = tmp_path / (original.stem + extension)
        sample.write_bytes(original.read_bytes())
        accepted = upload.preprocess(FileData(path=str(sample), orig_name=sample.name))
        script, brand = ui.on_file_upload(accepted)
        assert brand == "YASKAWA" and script == original.read_text(encoding="utf-8")
        program = ui.registry.get(brand).parser.parse(script)
        assert len(program.positions) == 7
        assert sum(isinstance(a, MoveAction) for a in program.actions) == 8
        assert [a.duration for a in program.actions if isinstance(a, WaitTimeAction)] == [500, 300]


@pytest.mark.parametrize("target", ["FANUC", "YASKAWA", "KUKA", "RUBY"])
def test_abb_named_io_draft_has_no_native_export(target):
    sample = Path(__file__).resolve().parents[2] / "examples/ABB/abb_sample.mod"
    output, report, status = ui.do_convert(sample.read_text(encoding="utf-8"), "ABB", target)
    assert output and "<<<" not in output and "程式碼草稿｜13/13 條｜不可部署" in status
    assert "doGripper（輸出）" in report and "diGripped（輸入）" in report
    assert "int()" not in report and "invalid literal" not in report
    assert ui.export_script(output, target) is None


@pytest.mark.parametrize("target", ["FANUC", "ABB", "KUKA", "RUBY"])
def test_yaskawa_code_preview_keeps_native_export_blocked(target, monkeypatch):
    sample = Path(__file__).resolve().parents[2] / "examples/YASKAWA/yaskawa_sample.JBI"
    # Seed a prior successful native conversion and pending AI action.
    assert ui.do_convert("DELAY 1000", "RUBY", "YASKAWA")[0]
    monkeypatch.setattr(ui, "_last_action", {"source": "llm", "action": "modify_speed"})
    monkeypatch.setattr(ui.assistant, "_call_ollama", lambda *_: pytest.fail("preview must not call Ollama"))
    target_update, report, status, download, original_button, draft_button, export_button = ui.convert_for_ui(
        sample.read_text(encoding="utf-8"), "YASKAWA", target
    )
    output = target_update["value"]
    assert output and "<<<" not in output and "程式碼草稿" in report
    assert target_update["label"] == f"{target} 程式碼草稿｜10/10 條｜不可部署"
    assert "待映射" in report and "已轉換" in report
    assert "L33–35、L41–43、L47–48" in report
    assert download["value"] is None and download["visible"] is False
    assert export_button["interactive"] is False and export_button["value"] == "匯出初步程式"
    assert original_button['interactive'] is False and draft_button['interactive'] is True
    assert ui.assistant.current_result is None and ui._last_action is None
    assert ui.export_script(output, target) is None
    assert "不能正式匯出" in report and "來源註解不執行" in report
    assert "value" not in ui.apply_pending_action()[0]
    assert ui.export_script("manually edited target text", target) is None
    monkeypatch.setattr(ui.assistant, "chat_target",
                        lambda *_: ("", {"action": "invent_mapping", "params": {}}))
    response = ui.chat_respond("請補上缺少的值並輸出", [])
    assert "未修改程式" in response[0][-1]["content"]
    assert "value" not in response[4]


@pytest.mark.parametrize("source,filename", [("ABB", "abb_sample.mod"), ("YASKAWA", "yaskawa_sample.JBI")])
def test_same_brand_motion_is_returned_verbatim(source, filename):
    sample = Path(__file__).resolve().parents[2] / "examples" / source / filename
    output, report, status = ui.do_convert(sample.read_text(encoding="utf-8"), source, source)
    assert output and "<<<" not in output
    assert status == report == "無修改"
    assert output == sample.read_text(encoding='utf-8')
    assert Path(ui.download_original(output, source)).read_bytes() == output.encode('utf-8')


def test_copied_draft_cannot_be_exported_after_new_successful_conversion():
    sample = Path(__file__).resolve().parents[2] / "examples/YASKAWA/yaskawa_sample.JBI"
    draft = ui.do_convert(sample.read_text(encoding="utf-8"), "YASKAWA", "FANUC")[0]
    assert ui.do_convert("DELAY 1000", "RUBY", "YASKAWA")[0]
    assert ui._preview_active is False
    assert ui.export_script(draft, "FANUC") is None


def test_unsupported_code_preview_is_explicit_in_ui():
    output, report, status = ui.do_convert("WAIT 1.0(sec)", "FANUC", "UNKNOWN")
    assert output == "" and "尚未支援" in report and "錯誤" in status


@pytest.mark.parametrize("prior", ["partial", "native"])
def test_source_or_target_change_clears_preview_native_and_download(prior):
    if prior == "partial":
        sample = Path(__file__).resolve().parents[2] / "examples/YASKAWA/yaskawa_sample.JBI"
        output = ui.do_convert(sample.read_text(encoding="utf-8"), "YASKAWA", "FANUC")[0]
        target = "FANUC"
    else:
        output = ui.do_convert("DELAY 1000", "RUBY", "YASKAWA")[0]
        target = "YASKAWA"
    update, report, status, download, original, draft, export, confirm, description = ui.clear_conversion()
    assert update["value"] == "" and update["label"] == "轉換結果" and report == ""
    assert download["value"] is None and download["visible"] is False
    assert export["interactive"] is False and confirm["visible"] is False
    assert original['interactive'] is False and draft['interactive'] is False
    assert ui.assistant.current_result is None and ui._last_action is None
    assert ui.export_script(output, target) is None


def test_complete_native_conversion_still_exports(tmp_path, monkeypatch):
    monkeypatch.setattr(ui.tempfile, "mkdtemp", lambda: str(tmp_path))
    output, _, status = ui.do_convert("DELAY 1000", "RUBY", "YASKAWA")
    assert "轉換完成" in status and ui._preview_active is False
    exported = Path(ui.export_script(output, "YASKAWA"))
    assert exported.suffix == ".jbi" and exported.read_bytes() == output.encode("utf-8")
