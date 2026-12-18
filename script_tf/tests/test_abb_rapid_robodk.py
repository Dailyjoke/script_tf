"""RoboDK 6.2.4 ABB source cases, RobotWare 6.16.04."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.ir import CallAction, CommentAction, MoveAction, RawAction, WaitTimeAction
from ui import app

BASE = ROOT / "tests/fixtures/robodk" / "ABB_IRB1600"
P03 = BASE / "IRB1600_P03_IRC5_ROBTARGETS.mod"
P04 = BASE / "P04.mod"
P05 = BASE / "P05.mod"
cv = app.assistant.converter


def parse(text):
    return cv.registry.get("ABB").parser.parse(text).actions


def test_p04_structure_and_waits():
    text = P04.read_text(encoding="utf8")
    actions = parse(text)
    assert not any(isinstance(a, CallAction) for a in actions)
    by_line = {a.source_line: a for a in actions}
    for n in (1, 2, 3, 4, 5, 14, 19, 20):
        assert by_line[n].source_text == text.splitlines()[n-1]
        assert isinstance(by_line[n], CommentAction if n <= 5 else RawAction)
    assert [(a.source_line, a.duration) for a in actions if isinstance(a, WaitTimeAction)] == [
        (23, 500), (24, 1000), (25, 2000)]
    for target in ("FANUC", "KUKA"):
        r = cv.convert(text, "ABB", target)
        assert r.is_preview and not r.success
        assert "CALL " not in r.target_script and "%%%()" not in r.target_script
        assert sum(x.ir_action_type == "WaitTimeAction" and x.status == "ok" for x in r.records) == 3


def test_unknown_declarations_and_real_call():
    actions = parse("MODULE Example(SYSMODULE)\nLOCAL PERS custom x;\n"
                    "VAR mystery y;\nCONST unknown z:=1;\nMystery data x;\nRunCycle;")
    assert isinstance(actions[0], CommentAction)
    assert all(isinstance(a, RawAction) for a in actions[1:-1])
    assert isinstance(actions[-1], CallAction) and actions[-1].program_name == "RunCycle"


@pytest.mark.parametrize("path", [P03, P04, P05])
def test_original_download_and_blocked_export(path):
    raw = path.read_bytes()
    text = raw.decode("utf8")
    try:
        for target in ("FANUC", "KUKA", "YASKAWA"):
            code, _, _ = app.do_convert(text, "ABB", target)
            assert app.export_script(code, target) is None
        code, report, _ = app.do_convert(text, "ABB", "ABB",
                                        dict(text=text, bytes=raw, name=path.name))
        assert report == "無修改" and code == text
        assert Path(app.download_original(code, "ABB")).read_bytes() == raw
        assert path.read_bytes() == raw
    finally:
        app.clear_conversion()


def test_p03_sequence_and_context():
    text = P03.read_text(encoding="utf8")
    body = [a for a in parse(text) if isinstance(a, (MoveAction, WaitTimeAction))]
    assert [a.source_line for a in body] == [27, 28, 29, 30, 31, 32]
    assert body[4].duration == 500
    moves = [a for a in body if isinstance(a, MoveAction)]
    assert [a.target.name for a in moves] == ["START", "APPROACH", "MID", "END", "START"]
    assert [a.source_context.representation for a in moves] == [
        "jointtarget", "jointtarget", "robtarget", "robtarget", "jointtarget"]
    assert [a.velocity for a in moves] == [None, None, 100, 500, None]
    for a in moves:
        assert a.velocity_percent is None and a.source_context.tool == "tool0"
        assert a.source_context.frame == "ABBIRB160010145Base"
        assert a.source_context.blend == "z1" and a.source_text == text.splitlines()[a.source_line-1]


@pytest.mark.parametrize("gap", ["", " ", "\t  "])
def test_tool_gap(gap):
    move, = parse("MoveL p,v100,fine,tool0" + gap + r"\WObj := wobj0; ! note")
    assert move.source_context.frame == "wobj0"
    assert move.source_context.speed_text == "v100" and move.source_text.endswith("! note")


def test_p05_speed_sequence_and_reports():
    text = P05.read_text(encoding="utf8")
    moves = [a for a in parse(text) if isinstance(a, MoveAction)]
    assert [a.source_line for a in moves] == [27, 28, 29, 30, 31]
    assert [a.velocity for a in moves] == [None, None, 100, 250, 500]
    assert [a.source_context.speed_text for a in moves[2:]] == [
        "v100", "[250.00,500,5000,1000]", "v500"]
    assert all(a.velocity_percent is None for a in moves)
    for target in ("FANUC", "KUKA", "YASKAWA"):
        report = cv.code_preview(text, "ABB", target).report()
        for a in moves[2:]:
            assert f"L{a.source_line} " in report and a.source_context.speed_text in report
            assert f"v_tcp={a.velocity:g} mm/s" in report
        with pytest.raises(ValueError, match="ABB motion"):
            cv.convert(text, "ABB", target)


@pytest.mark.parametrize("command", ["MoveJ", "MoveAbsJ"])
def test_inline_joint_speed(command):
    literal = "[ 250.00, 500, 5000, 1000 ]"
    move, = parse(f"{command} p,{literal},z1,tool0;")
    assert move.source_context.speed_text == literal
    assert move.velocity is move.velocity_percent is None


@pytest.mark.parametrize("speed", ["[250,500,5000]", "[250,500,5000,x]", "[250,500,5000,1e999]",
                                   "[250,500,5000,1000,5]", "[0,500,5000,1000]"])
def test_unresolved_inline_speed(speed):
    text = f"MoveL p,{speed},fine,tool0;"
    move, = parse(text)
    assert move.velocity is None and move.source_context.speed_text == speed
    assert "來源速度待確認" in cv.code_preview(text, "ABB", "FANUC").report()


def test_literal_cannot_bypass_numeric_jointtarget_guard():
    with pytest.raises(ValueError, match="jointtarget"):
        parse("MoveAbsJ 1,[250,500,5000,1000],fine,tool0;")


@pytest.mark.parametrize("word", ["PeRs", "ENDRECORD", "RETURN", "ConfJ"])
def test_reserved_or_configuration_word_is_not_a_call(word):
    action, = parse(word + ";")
    assert isinstance(action, RawAction)
