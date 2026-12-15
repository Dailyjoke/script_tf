"""Executable acceptance of the supplied v1.0–v1.3 draft contract.

003 and 008 originals are not present: their documented shapes are synthesized
here, without treating invented values as commissioned robot positions.
"""
import math
from pathlib import Path
import re
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.converter import Converter
from core.registry import BrandRegistry
from core.fanuc_abb_draft import build_fanuc_abb_draft, parse_positions, wpr_quaternion

ROOT = Path(__file__).resolve().parents[2]


def cart(key, xyz=(500, 0, 300), wpr=(0, 0, 0)):
    fields = ', '.join(f'{k}={v} {"mm" if k in "XYZ" else "deg"}' for k, v in zip('XYZWPR', xyz + wpr))
    return f"P[{key}]{{ GP1: UF:0, UT:1, CONFIG:'N U T, 0, 0, 0', {fields} }};"


def joint(key):
    return f'P[{key}]{{ GP1: UF:0, UT:1, ' + ', '.join(f'J{i}={25 if i == 3 else 0} deg' for i in range(1, 7)) + ' };'


POSITIONS = cart(1) + '\n' + joint(2) + '\n' + cart(3, xyz=(10, 0, 0))


def ls(body, positions=POSITIONS, name='ACCEPTANCE'):
    return f'/PROG {name}\n/ATTR\nDEFAULT_GROUP = 1,*,*,*,*;\n/MN\n{body}\n/POS\n{positions}\n/END'


@pytest.fixture
def converter():
    registry = BrandRegistry()
    registry.load_all()
    return Converter(registry)


def draft(body, positions=POSITIONS, name='ACCEPTANCE'):
    return build_fanuc_abb_draft(ls(body, positions, name))


def movement(preview):
    return [i for i in preview.instructions if i.operation.kind in {'joint', 'linear'}]


def test_v10_pick_place(converter):
    source = (ROOT / 'examples/FANUC/fanuc_sample.ls').read_text(encoding='utf-8')
    p = converter.code_preview(source, 'FANUC', 'ABB')
    assert p.code.startswith('MODULE PICK_PLACE_DRAFT\n')
    assert '    PROC PICK_PLACE()' in p.code
    moves = movement(p)
    assert [i.operation.source_point for i in moves] == ['P[1]', 'P[2]', 'P[3]', 'P[4]', 'P[5]', 'P[6]', 'P[7]', 'P[1]']
    assert all('TODO_MISSING_POS' in i.missing for i in moves)
    assert all(i.code.startswith('!') for i in moves)
    assert 'WaitTime 0.5;' in p.code and 'WaitTime 0.3;' in p.code
    assert 'TODO_DO_1,1;' in p.code and 'TODO_DI_1,1;' in p.code
    assert 't_UT1_TODO' in p.code and 'wobj_UF0_TODO' in p.code
    assert '50%' in p.report() and 'CNT30' in p.report()
    assert not any(s in p.code for s in ('tool0', 'wobj0', '[[0,0,0]', 'z30', 'rot :=', 'VAR robtarget'))
    assert all(i.operation.source_text == source.splitlines()[i.operation.source_line-1] for i in p.instructions)
    assert p.code.index('! 夾取工件') < p.code.index('SetDO') < p.code.index('WaitTime 0.5;')


def test_v10_mixed_003_shapes(converter):
    # Joint P1 and Cartesian P2 as documented in record 003.
    source = ls('1:J P[1] 50% FINE ;\n2:J P[2] 50% CNT30 ;\n3:L P[2] 200mm/sec FINE ;\n4:L P[1] 200mm/sec FINE ;', joint(1)+'\n'+cart(2))
    p = converter.code_preview(source, 'FANUC', 'ABB')
    moves = movement(p)
    assert [i.target_instruction for i in moves] == ['MoveAbsJ', 'MoveJ', 'MoveL', 'MoveL']
    assert 'ERR_UNSUPPORTED_L_JOINT' in moves[-1].missing
    assert 'MoveAbsJ' not in moves[-1].code
    assert '! VAR jointtarget p1;' in p.code and '! VAR robtarget p2;' in p.code
    assert 'CONFIG' in p.code and 'TODO_CONFDATA' in p.report()


@pytest.mark.parametrize('change', [
    lambda x: x.replace('GP1:', 'GP2:'),
    lambda x: x.replace('R=0 deg', ''),
    lambda x: x.replace("CONFIG:'N U T, 0, 0, 0',", ''),
    lambda x: x.replace('R=0 deg', 'R=0 deg, J1=0 deg'),
    lambda x: x.replace('R=0 deg', 'R=0 deg, E1=0 mm'),
    lambda x: x.replace('X=500 mm', 'X=500 deg'),
    lambda x: x.replace('R=0 deg', 'R=0 deg, GP2: J1=0 deg'),
    lambda x: x + '\n' + x,
])
def test_v10_incomplete_mixed_external_duplicate_or_wrong_group_does_not_guess(change):
    p = draft('J P[1] 50% FINE', change(cart(1)))
    assert 'TODO_MISSING_POS' in movement(p)[0].missing


@pytest.mark.parametrize('wpr', [(-180, 0, 45), (23, -31, 67), (12, 90, 34), (12, -90, 34)])
def test_v10_quaternion_representation(wpr):
    q = wpr_quaternion(*wpr)
    assert math.isclose(sum(v*v for v in q), 1)
    if wpr == (-180, 0, 45):
        expected = (0, -.92387953, -.38268343, 0)
        assert abs(sum(a*b for a, b in zip(q, expected))) == pytest.approx(1, abs=1e-8)
        assert abs(sum(a*-b for a, b in zip(q, expected))) == pytest.approx(1, abs=1e-8)
        assert abs(q[0]) < .01 and abs(q[3]) < .01
    # Compare Rz*Ry*Rx against the quaternion matrix, not only normalization.
    w, p, r = map(math.radians, wpr)
    expected_x = (math.cos(r)*math.cos(p), math.sin(r)*math.cos(p), -math.sin(p))
    a, b, c, d = q
    assert (1-2*(c*c+d*d), 2*(b*c+a*d), 2*(b*d-a*c)) == pytest.approx(expected_x)


def test_v11_008_abc_order_and_types():
    p = draft('PR[1]=P[1]\nPR[1,3]=PR[1,3]+50\nL PR[1] 200mm/sec FINE\nPR[2]=P[2]\nPR[2,3]=PR[2,3]-10\nJ PR[2] 50% FINE\nPR[3,3]=100\nL PR[3] 200mm/sec FINE')
    assert p.code.index('pr1 := p1;') < p.code.index('pr1.trans.z := pr1.trans.z+50;') < p.code.index('MoveL pr1')
    assert p.code.index('pr2 := p2;') < p.code.index('pr2.robax.rax_3 := pr2.robax.rax_3-10;') < p.code.index('MoveAbsJ pr2')
    assert 'TODO_MISSING_PR' in movement(p)[-1].missing
    assert 'pr3.trans.z :=' not in p.code
    assert 'VAR/PERS' in p.code and 'TODO_PR_LIFETIME' in p.report()


@pytest.mark.parametrize('body,expected', [
    ('IF (R[1]=1),JMP LBL[10]\nPR[1]=P[1]\nLBL[10]', 'TODO_PR_PARTIAL_INIT'),
    ('IF (R[1]=1),JMP LBL[10]\nEND\nLBL[10]\nPR[1]=P[1]', None),
    ('IF (R[1]=1),JMP LBL[10]\nPR[1]=P[1]\nJMP LBL[20]\nLBL[10]\nPR[1]=P[3]\nLBL[20]', None),
    ('IF (R[1]=1),JMP LBL[10]\nPR[1]=P[1]\nJMP LBL[20]\nLBL[10]\nPR[1]=P[2]\nLBL[20]', 'TODO_PR_TYPE_CONFLICT'),
    ('CALL OTHER', 'TODO_MISSING_PR'),
    ('PR[1]=P[1]\nCALL OTHER', 'TODO_MISSING_PR'),
    ('CALL OTHER\nPR[1]=P[1]', None),
    ('PR[1]=P[1]\nPR[2]=PR[1]\nPR[1]=PR[2]', None),
    ('JMP LBL[20]\nLBL[10]\nPR[1]=P[1]\nLBL[20]\nIF (R[1]=1),JMP LBL[10]', 'TODO_PR_PARTIAL_INIT'),
])
def test_v11_reachable_paths(body, expected):
    p = draft(body + '\nL PR[1] 200mm/sec FINE')
    item = movement(p)[-1]
    diagnostics = {s for s in item.missing if s.startswith('TODO_PR_') or s == 'TODO_MISSING_PR'}
    assert diagnostics == ({expected} if expected else set())


def test_v11_conditional_values_are_never_folded():
    p = draft('IF (R[1]=1),JMP LBL[10]\nPR[1]=P[1]\nJMP LBL[20]\nLBL[10]\nPR[1]=P[3]\nLBL[20]\nL PR[1] 200mm/sec FINE')
    assert 'pr1 := p1;' in p.code and 'pr1 := p3;' in p.code
    assert 'MoveL pr1' in p.code


def test_v12_archived_sample():
    source = (ROOT / 'reference/SAMPLE_OFFSET_V12.LS.txt').read_text(encoding='utf-8')
    p = build_fanuc_abb_draft(source)
    a, b, c, d = movement(p)
    assert 'Offs(p1,' in a.code and 'RelTool(p1,' in b.code
    assert 'TODO_OFFSET_FRAME' in a.missing and 'TODO_OFFSET_FRAME' in b.missing
    assert 'ERR_OFFSET_PR_NOT_CARTESIAN' in c.missing and 'Offs(' not in c.code
    assert 'TODO_OFFSET_ROTATION' in d.missing and 'RelTool(' not in d.code
    points = parse_positions(source)
    base, offset = points['1'].values, points['2'].values
    assert tuple(base[i]+offset[i] for i in range(3)) == (510, 0, 300)
    q = wpr_quaternion(*base[3:])
    a, b, c, d = q
    rotated_x = (1-2*(c*c+d*d), 2*(b*c+a*d), 2*(b*d-a*c))
    assert tuple(base[i]+10*rotated_x[i] for i in range(3)) == pytest.approx((500, 10, 300))


@pytest.mark.parametrize('modifier,blocked', [
    ('', False), ('PR[1,6]=15', True), ('PR[1,4]=R[1]', True),
    ('PR[1,4]=10\nPR[1,4]=0\nPR[1,5]=0\nPR[1,6]=0', False),
    ('PR[1,4]=10\nPR[1]=P[3]', False),
    ('IF (R[1]=1),JMP LBL[10]\nPR[1,6]=15\nLBL[10]', True),
    ('LBL[10]\nPR[1,6]=15\nIF (R[1]=1),JMP LBL[10]\nPR[1,6]=0', False),
])
@pytest.mark.parametrize('offset', ['Offset', 'Tool_Offset'])
def test_v12_dynamic_rotation_guard(modifier, blocked, offset):
    p = draft(f'PR[1]=P[3]\n{modifier}\nL P[1] 200mm/sec FINE {offset},PR[1]')
    item = movement(p)[-1]
    assert ('TODO_OFFSET_ROTATION' in item.missing) is blocked
    assert ('Offs(' in item.code or 'RelTool(' in item.code) is not blocked


RETRY = '''R[1]=0
R[3]=0
LBL[10]
R[1]=R[1]+1
IF (R[1]=R[2]),JMP LBL[20]
IF (R[1]<3),JMP LBL[10]
JMP LBL[30]
LBL[20]
R[3]=1
JMP LBL[90]
LBL[30]
R[3]=(-1)
LBL[90]
END'''


def execute_rapid_subset(code, success):
    """Evaluate the actual generated instructions using a bounded tiny model."""
    rows = [i.code for i in code.instructions]
    labels = {text[:-1]: index for index, text in enumerate(rows) if re.fullmatch(r'lbl_\w+:', text or '')}
    registers, trace = {'r2': success}, []
    index = 0
    def expr(text):
        # Test-only evaluator accepts only numbers/registers and +/-, no eval.
        text = text.replace('(', '').replace(')', '').replace(' ', '')
        parts = re.findall(r'[+-]?(?:r\d+|\d+)', text)
        assert ''.join(parts) == text
        return sum((-1 if part.startswith('-') else 1) * (registers[part.lstrip('+-')] if part.lstrip('+-').startswith('r') else int(part.lstrip('+-'))) for part in parts)
    for _ in range(100):
        text = rows[index]
        if text == 'RETURN;':
            return registers['r1'], registers['r3'], trace
        if text.endswith(':'):
            trace.append(int(re.search(r'\d+', text)[0]))
        elif match := re.fullmatch(r'(r\d+) := (.+);', text):
            registers[match[1]] = expr(match[2])
        elif match := re.fullmatch(r'GOTO (\w+);', text):
            index = labels[match[1]]
            continue
        elif match := re.fullmatch(r'IF (.+?)(=|<)(.+) GOTO (\w+);', text):
            left, right = expr(match[1]), expr(match[3])
            if (left == right) if match[2] == '=' else (left < right):
                index = labels[match[4]]
                continue
        else:
            raise AssertionError(text)
        index += 1
    raise AssertionError('step limit reached')


@pytest.mark.parametrize('success,count,result,trace', [
    (1, 1, 1, [10,20,90]), (2, 2, 1, [10,10,20,90]),
    (3, 3, 1, [10,10,10,20,90]), (0, 3, -1, [10,10,10,30,90]),
])
def test_v13_actual_generated_retry_flow(success, count, result, trace):
    p = draft(RETRY)
    assert execute_rapid_subset(p, success) == (count, result, trace)
    assert 'WHILE' not in p.code
    assert 'TODO_CONTROLLER_VALIDATION' in p.report()


@pytest.mark.parametrize('body,expected', [
    ('JMP LBL[99]', 'ERR_LABEL_NOT_FOUND'),
    ('JMP LBL[20]\nLBL[20]\nLBL[20]', 'ERR_DUPLICATE_LABEL'),
    ('JMP LBL[20]\nIF R[1]=1 THEN\nLBL[20]\nENDIF', 'ERR_LABEL_SCOPE'),
    ('JMP LBL[R[1]]', 'TODO_UNSUPPORTED_SYNTAX'),
    ('JMP LBL[20]\n/END\n/PROG SECOND\n/MN\nLBL[20]', 'ERR_LABEL_SCOPE'),
])
def test_v13_invalid_targets_and_scope(body, expected):
    p = draft(body)
    assert expected in p.report()
    assert not any(i.code and i.code.startswith('GOTO') for i in p.instructions)
    assert 'LBL[' in p.code
    if expected == 'ERR_DUPLICATE_LABEL':
        assert 'lines 6,7' in p.report()


def test_v13_label_name_collision():
    p = draft('JMP LBL[10]\nLBL[10]\nEND', name='lbl_10')
    assert 'GOTO lbl_10_;' in p.code and 'lbl_10_:' in p.code


def test_draft_ui_export_and_same_brand(converter):
    from ui import app
    source = ls(RETRY)
    code, report, status = app.do_convert(source, 'FANUC', 'ABB')
    assert code == converter.code_preview(source, 'FANUC', 'ABB').code
    assert '不可部署' in status and 'TODO_CONTROLLER_VALIDATION' in report
    assert app.export_script(code, 'ABB') is None
    assert Path(app.download_draft(code, 'ABB')).read_text(encoding='utf-8') == code
    assert app.do_convert(source, 'FANUC', 'FANUC') == (source, '無修改', '無修改')


def test_wait_only_ui_retains_existing_formal_subset():
    from ui import app
    code, _, status = app.do_convert('WAIT 0.5(sec)', 'FANUC', 'ABB')
    assert 'WaitTime 0.5;' in code and '轉換完成' in status


@pytest.mark.parametrize('name', ['pr1', 'P1', 'R1', 'MODULE', '123-bad'])
def test_source_names_cannot_shadow_generated_data_or_reserved_words(name):
    p = draft('PR[1]=P[1]\nL PR[1] 200mm/sec FINE', name=name)
    assert f'PROC src_{name.replace("-", "_")}()' in p.code
    assert 'TODO_SOURCE_NAME' in p.report()


@pytest.mark.parametrize('mask', ['*,1,*,*,*', '1,1,*,*,*'])
def test_default_group_must_match_supported_single_gp1(mask):
    source = ls('J P[1] 50% FINE').replace('1,*,*,*,*', mask)
    assert 'TODO_MISSING_POS' in movement(build_fanuc_abb_draft(source))[0].missing


def test_component_expression_preserves_real_large_register():
    p = draft('PR[1]=P[1]\nPR[1,3]=PR[1,3]+R[999999]')
    assert 'pr1.trans.z := pr1.trans.z+r999999;' in p.code
    assert '! VAR num r1;' not in p.code
