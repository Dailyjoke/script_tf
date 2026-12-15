"""FANUC → KUKA v1.0 acceptance, using the real two requested inputs."""
from decimal import Decimal
from pathlib import Path
import re
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.converter import Converter
from core.fanuc_source import parse_positions, source_rows
from core.registry import BrandRegistry
from core.fanuc_kuka_draft import linear_speed

ROOT = Path(__file__).resolve().parents[2]
PICK = (ROOT / 'examples/FANUC/fanuc_sample.ls').read_text(encoding='utf-8')
MIXED = (ROOT / 'examples/FANUC/SAMPLE_POS_CHECK.ls').read_text(encoding='utf-8')


@pytest.fixture
def converter():
    registry = BrandRegistry()
    registry.load_all()
    return Converter(registry)


def preview(converter, source):
    return converter.code_preview(source, 'FANUC', 'KUKA')


def moves(p):
    return [i for i in p.instructions if i.operation.kind in {'joint', 'linear'}]


def replace_body(body):
    return MIXED.split('/MN')[0] + '/MN\n' + body + '\n/POS' + MIXED.split('/POS')[1]


def test_pick_place_exact_source_order_comments_and_no_executable_guesses(converter):
    p = preview(converter, PICK)
    assert p.code.startswith('DEF PICK_PLACE_DRAFT()\n') and p.code.endswith('\nEND')
    assert p.label == 'KUKA 程式碼草稿｜13/15 條｜不可部署'
    assert [i.operation.source_line for i in p.instructions] == [5,6,8,10,11,13,14,16,18,20,21,23,24,26,27]
    assert len(moves(p)) == 8
    assert [i.operation.source_point for i in moves(p)] == ['P[1]','P[2]','P[3]','P[4]','P[5]','P[6]','P[7]','P[1]']
    assert [i.operation.kind for i in p.instructions if i.operation.kind in {'wait_time','set_output','wait_input'}] == ['set_output','wait_time','wait_input','set_output','wait_time']
    assert [row.strip() for row in p.code.splitlines()[1:-1] if row.strip() and not row.lstrip().startswith(';')] == ['WAIT SEC 0.5','WAIT SEC 0.3']
    candidates = [row.strip() for row in p.code.splitlines() if re.match(r'\s*; (?:PTP|LIN) XP\d+', row)]
    assert [re.search(r'(PTP|LIN) (XP\d+)', row).groups() for row in candidates] == [
        ('PTP','XP1'),('LIN','XP2'),('LIN','XP3'),('LIN','XP4'),('PTP','XP5'),('LIN','XP6'),('LIN','XP7'),('PTP','XP1')]
    assert p.code.count('; $VEL.CP = 0.50 ; 500 mm/s → 0.50 m/s') == 2
    assert p.code.count('; $VEL.CP = 0.20') == 2 and '; $VEL.CP = 0.30' in p.code
    assert '; $OUT[<DO[1]映射>] = TRUE' in p.code and '; $OUT[<DO[1]映射>] = FALSE' in p.code
    assert '; WAIT FOR $IN[<DI[1]映射>] == TRUE' in p.code
    assert all('TODO_MISSING_POS' in ' '.join(i.missing) for i in moves(p))
    assert all(i.code.startswith('; ') for i in moves(p))
    assert '來源 50% FINE' in p.code and '來源 80% CNT30' in p.code
    positions = [p.code.index('; ' + row[1:].strip()) for row in PICK.splitlines() if row.startswith('!')]
    assert positions == sorted(positions)
    for i in p.instructions:
        assert i.operation.source_text == PICK.splitlines()[i.operation.source_line-1]
        assert f'L{i.operation.source_line} → KUKA ' in p.report()
    for forbidden in ('HOME','CONTINUE','TRIGGER','C_DIS','C_PTP','$APO.','$VEL_AXIS[1]','TOOL_DATA[','BASE_DATA[','$WORLD','$NULLFRAME','DEFDAT','DECL E6','S=','T=','Vel='):
        assert forbidden not in p.code
    assert '/POS 缺失' in p.code and '非已示教' in p.code


def test_actual_mixed_file_separates_sections_and_types(converter):
    p = preview(converter, MIXED)
    assert len(p.instructions) == 4 and p.displayed_count == 2
    assert [i.target_instruction for i in moves(p)] == ['PTP','PTP']
    assert '; DECL E6AXIS XP1 ; 型別候選' in p.code
    assert '; DECL E6POS XP2 ; 型別候選' in p.code
    assert 'CONFIG' in p.code and 'N U T, 0, 0, 0' in p.code
    assert 'ABC 表示候選 A=45, B=0, C=-180' in p.code
    assert 'TODO_KUKA_ST' in p.report()
    assert all(i.status != '未支援' for i in p.instructions)
    rows, attrs = source_rows(MIXED)
    assert len(rows) == 4 and len(attrs) > 10
    assert {point.kind for point in parse_positions(MIXED).values()} == {'joint','cartesian'}
    assert all('GP1:' not in i.operation.source_text and 'OWNER' not in i.operation.source_text for i in p.instructions)
    assert '; /ATTR OWNER' in p.code and 'S=2' not in p.code and 'T=35' not in p.code
    assert 'A1=0' not in p.code and 'X=550' not in p.code


@pytest.mark.parametrize('key,allowed', [('2', True), ('1', False)])
def test_cartesian_lin_and_joint_lin_counterexample(converter, key, allowed):
    source = replace_body(f'L P[{key}] 200mm/sec FINE ;')
    p = preview(converter, source)
    item = p.instructions[0]
    assert item.target_instruction == 'LIN'
    assert ('ERR_UNSUPPORTED_LIN_AXIS' in p.report()) is not allowed
    assert ('; LIN XP' in p.code) is allowed
    assert 'PTP XP' not in p.code
    assert 'TODO_START_CONFIGURATION' in p.report()
    assert item.operation.source_text in source


@pytest.mark.parametrize('source', [
    'L P[1] 200mm/sec FINE Offset,PR[1]',
    'L P[1] 200mm/sec FINE Tool_Offset,PR[1]',
    'J P[1] 50% FINE Offset,PR[1]',
    'L P[1] 200mm/sec FINE Offset,PR[R[1]]',
    'L P[1] 200mm/sec FINE OFFSET,PR[1]',
    'L P[1] 200mm/sec FINE Offset,PR[1] Extra',
])
def test_unsupported_offsets_never_become_nominal_moves(converter, source):
    p = preview(converter, replace_body(source))
    assert 'TODO_UNSUPPORTED_OFFSET' in p.report()
    assert source in p.code and source in p.report()
    assert p.instructions[0].code is None and p.displayed_count == 0
    assert not re.search(r'; (?:LIN|PTP) XP', p.code)
    assert '$VEL.CP =' not in p.code


@pytest.mark.parametrize('body,marker,has_candidate', [
    ('PR[1]=P[1]','TODO_PR_LIFETIME',True), ('PR[1,3]=100','TODO_MISSING_PR',False),
    ('J PR[1] 50% FINE','TODO_MISSING_PR',False), ('L PR[1] 200mm/sec FINE','TODO_MISSING_PR',False),
    ('JMP LBL[10]','TODO_UNSUPPORTED_CONTROL_FLOW',False), ('LBL[10]','TODO_UNSUPPORTED_CONTROL_FLOW',False),
    ('IF (R[1]=1),JMP LBL[10]','TODO_UNSUPPORTED_CONTROL_FLOW',False), ('R[1]=1','TODO_UNSUPPORTED_SYNTAX',False),
    ('L P[2] 200mm/sec FINE Extra','TODO_UNSUPPORTED_SYNTAX',False),
])
def test_pr_diagnostics_and_future_features_preserve_whole_source(converter, body, marker, has_candidate):
    p = preview(converter, replace_body(body))
    assert marker in p.report() and body in p.code
    assert len(p.instructions) == 1 and (p.instructions[0].code is not None) is has_candidate
    if has_candidate:
        assert '; DECL E6AXIS PR1' in p.instructions[0].code
    assert not re.search(r'; (?:LIN|PTP) XP', p.code)


@pytest.mark.parametrize('speed,expected', [('500','0.50'),('200','0.20'),('300','0.30'),('12.5','0.0125'),('0.001','0.000001')])
def test_decimal_speed_candidates_without_rounding(converter, speed, expected):
    assert linear_speed(speed) == expected
    p = preview(converter, f'L P[1] {speed}mm/sec FINE')
    assert f'; $VEL.CP = {expected}' in p.code
    assert 'Vel=' not in p.code


@pytest.mark.parametrize('body', ['WAIT -1(sec)','L P[1] 50% FINE','J P[1] 200mm/sec FINE','J P[1] 101% FINE'])
def test_invalid_units_and_values_are_not_executable(converter, body):
    p = preview(converter, body)
    assert p.instructions[0].code is None and body in p.code


@pytest.mark.parametrize('change', [
    lambda s: s.replace('GP1:', 'GP2:'),
    lambda s: s.replace('DEFAULT_GROUP = 1,*,*,*,*', 'DEFAULT_GROUP = *,1,*,*,*'),
    lambda s: s.replace('R =    45.000 deg', ''),
    lambda s: s.replace("CONFIG : 'N U T, 0, 0, 0',", ''),
    lambda s: s.replace('R =    45.000 deg', 'R = 45.000 deg, E1=10 mm'),
])
def test_incomplete_or_unsupported_points_do_not_gain_target_type(converter, change):
    p = preview(converter, change(replace_body('J P[2] 50% FINE')))
    assert 'TODO_MISSING_POS' in p.report()
    assert 'DECL E6POS XP2' not in p.code and 'DECL E6AXIS XP2' not in p.code
    assert '; PTP XP2' in p.code


@pytest.mark.parametrize('middle', ['', 'DO[9]=ON', 'WAIT 0.1(sec)', 'WAIT DI[9]=OFF'])
def test_mixed_motion_with_and_without_io_advance_barriers(converter, middle):
    body = '\n'.join(s for s in ['J P[5] 80% CNT30', middle, 'L P[6] 200mm/sec FINE'] if s)
    p = preview(converter, body)
    assert len(p.instructions) == (3 if middle else 2)
    assert '; PTP XP5' in p.code and '; LIN XP6' in p.code
    assert p.code.index('; PTP XP5') < p.code.index('; LIN XP6')
    if middle:
        rendered = 'WAIT SEC 0.1' if middle == 'WAIT 0.1(sec)' else middle
        assert p.code.index('; PTP XP5') < p.code.index(rendered) < p.code.index('; LIN XP6')
    assert 'C_DIS' not in p.code and 'C_PTP' not in p.code
    assert 'CONTINUE' not in p.code and 'TRIGGER' not in p.code


def test_cp_to_ptp_does_not_invent_approximation(converter):
    p = preview(converter, 'L P[7] 500mm/sec CNT50\nJ P[1] 50% FINE')
    assert p.code.index('; LIN XP7') < p.code.index('; PTP XP1')
    assert 'TODO_APPROXIMATION' in p.report() and 'C_DIS' not in p.code


def test_ui_draft_download_formal_lock_and_same_brand(converter):
    from ui import app
    code, report, status = app.do_convert(PICK, 'FANUC', 'KUKA')
    p = preview(converter, PICK)
    assert code == p.code and report == p.report() and status == p.label
    assert app.export_script(code, 'KUKA') is None
    file = Path(app.download_draft(code, 'KUKA'))
    assert file.name == 'kuka_DRAFT.txt' and file.read_text(encoding='utf-8') == code
    assert app.do_convert(MIXED, 'FANUC', 'FANUC') == (MIXED, '無修改', '無修改')


def test_preview_never_calls_emitter_and_wait_only_subset_stays_available(converter):
    emitter = Mock()
    converter.registry.get('KUKA').emitter = emitter
    preview(converter, PICK)
    emitter.emit.assert_not_called()
    p = preview(converter, 'WAIT 0.5(sec)')
    assert not p.missing and p.instructions[0].code == 'WAIT SEC 0.5'


def test_multiple_programs_are_not_merged_as_executable_flow(converter):
    p = preview(converter, MIXED + '\n/PROG SECOND\n/MN\nWAIT 1(sec)\n/END')
    assert 'TODO_PROGRAM_SCOPE' in p.report()
    assert not any(i.code for i in p.instructions)
