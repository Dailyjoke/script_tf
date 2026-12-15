from pathlib import Path

import pytest

from core.ir import MoveAction, MotionType
from ui import app

SAMPLE = Path(__file__).with_name('fixtures') / 'abb_speeddata.mod'
GOOD = SAMPLE.read_text(encoding='utf8')
LEGACY = (SAMPLE.parents[3] / 'examples/ABB/abb_sample_origin_output.mod').read_text(encoding='utf8')


def motion(text):
    program = app.registry.get('ABB').parser.parse(text)
    move, = [a for a in program.actions if isinstance(a, MoveAction)]
    return move


@pytest.mark.parametrize('target', ['FANUC', 'KUKA', 'YASKAWA'])
def test_legacy_diagnostic(target):
    code, report, _ = app.do_convert(LEGACY, 'ABB', target)
    assert not code and app.export_script(code, target) is None
    for detail in ['ABB line 10', 'MoveAbsJ 1,,fine,;', '缺速度', '缺工具', '不是有效的 jointtarget']:
        assert detail in report
    with pytest.raises(ValueError, match='jointtarget'):
        app.assistant.converter.convert(LEGACY, 'ABB', target)


@pytest.mark.parametrize('target', ['FANUC', 'KUKA', 'YASKAWA'])
def test_constant_speeddata(target):
    move = motion(GOOD)
    assert move.source_line == 5 and move.motion_type == MotionType.LINEAR
    assert move.source_context.speed_text == 'sTravel'
    assert (move.velocity, move.velocity_percent) == (500, None)
    draft = app.assistant.converter.code_preview(GOOD, 'ABB', target)
    row, = draft.instructions
    assert row.status == '待映射' and '<點:pTest>' in row.code
    assert 'sTravel' in draft.report() and 'v_tcp=500 mm/s' in draft.report()
    with pytest.raises(ValueError, match='ABB motion'):
        app.assistant.converter.convert(GOOD, 'ABB', target)


@pytest.mark.parametrize('source', [
    GOOD.replace(',sTravel,', ',sOther,'),
    GOOD.replace(',sTravel,', ',v1234,'),
    GOOD.replace('500,30,200,15', '500,30,200'),
    GOOD.replace('500,30,200,15', '500,30,unknown,15'),
    GOOD.replace('CONST speeddata', 'VAR speeddata'),
    GOOD.replace('CONST speeddata', '! CONST speeddata'),
    GOOD.replace('PROC main()', 'CONST speeddata STRAVEL := [250,30,200,15];\n    PROC main()'),
])
def test_unresolved_speed_is_not_guessed(source):
    move = motion(source)
    assert move.velocity is move.velocity_percent is None
    report = app.assistant.converter.code_preview(source, 'ABB', 'FANUC').report()
    assert move.source_context.speed_text in report and '來源速度待確認' in report


@pytest.mark.parametrize('command,point', [('MoveJ','pTest'), ('MoveAbsJ','jTest')])
def test_joint_speed_is_not_percentage(command, point):
    source = GOOD.replace('MoveL pTest', f'{command} {point}')
    move = motion(source)
    assert move.motion_type == MotionType.JOINT
    assert move.velocity is move.velocity_percent is None
    assert move.source_context.speed_text == 'sTravel'


def test_speed_symbols_do_not_leak_between_parses():
    assert motion(GOOD.replace(',sTravel,', ',STRAVEL,')).velocity == 500
    assert motion('MoveL pTest,sTravel,fine,tool0;').velocity is None
    assert motion('MoveL pTest,v200,fine,tool0;').velocity == 200


def test_numeric_jointtarget_invalid_even_if_other_arguments_present():
    with pytest.raises(ValueError, match='jointtarget'):
        motion('MoveAbsJ 1,v100,fine,tool0;')


def test_local_constant_shadows_module_only_in_its_own_routine():
    text = GOOD.replace('PROC main()', 'PROC main()\nCONST speeddata sTravel := [125.5,60,400,20];')
    text = text.replace('ENDMODULE', 'PROC other()\nMoveL pTest,sTravel,fine,tool0;\nENDPROC\nENDMODULE')
    program = app.registry.get('ABB').parser.parse(text)
    assert [a.velocity for a in program.actions if isinstance(a, MoveAction)] == [125.5, 500]


def test_runtime_speed_override_does_not_fall_back_to_constant():
    text = GOOD.replace('sTravel,fine', r'sTravel\V:=runtimeSpeed,fine')
    code, report, _ = app.do_convert(text, 'ABB', 'KUKA')
    assert not code and '來源速度待確認' in report and 'runtimeSpeed' in report
    assert app.export_script(code, 'KUKA') is None
