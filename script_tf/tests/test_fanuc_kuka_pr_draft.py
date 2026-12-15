"""KUKA PR v1.1 text contract, added before implementing PR rendering."""
from pathlib import Path
import re
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ui import app as ui
from core.fanuc_source import parse_positions

ROOT = Path(__file__).resolve().parents[2]
STD_PATH = ROOT / 'examples/FANUC/SAMPLE_PR_V11_STD.ls'
if STD_PATH.exists():
    SAMPLE = STD_PATH.read_text(encoding='utf-8-sig')
else:
    # This fixture is already defined by the existing Yaskawa PR regression.
    from tests.test_fanuc_yaskawa_pr_draft import SAMPLE
ORIGINAL = (ROOT / 'examples/FANUC/SAMPLE_PR_V11.ls').read_text(encoding='utf-8-sig')


@pytest.fixture(autouse=True)
def session(monkeypatch):
    ui.clear_conversion()
    monkeypatch.setattr(ui, '_write_download', lambda name, content: name)
    yield
    ui.clear_conversion()


def preview(source=SAMPLE):
    return ui.assistant.converter.code_preview(source, 'FANUC', 'KUKA')


def source(body):
    return '/PROG PR_CHECK\n/MN\n' + body + '\n/POS' + SAMPLE.split('/POS', 1)[1]


def row(p, text):
    return next(i for i in p.instructions if re.sub(r'^\d+\s*:\s*', '', i.operation.source_text.strip()).rstrip(';').strip() == text)


def tags(item):
    return {reason.split()[0] for reason in item.missing}


def test_std_cartesian_joint_and_missing_pr_candidates_follow_source_order():
    p = preview()
    a = row(p, 'PR[1]=P[1]')
    z = row(p, 'PR[1,3]=PR[1,3]+50')
    lin = row(p, 'L PR[1] 200mm/sec FINE')
    b = row(p, 'PR[2]=P[2]')
    j3 = row(p, 'PR[2,3]=PR[2,3]-10')
    ptp = row(p, 'J PR[2] 50% FINE')
    assert a.code and '; DECL E6POS PR1' in a.code and '; PR1 = XP1' in a.code
    assert z.code and '; PR1.Z = PR1.Z + 50' in z.code and 'mm' in z.code
    assert lin.code and '; LIN PR1' in lin.code
    assert b.code and '; DECL E6AXIS PR2' in b.code and '; PR2 = XP2' in b.code
    assert j3.code and '; PR2.A3 = PR2.A3 - 10' in j3.code and 'deg' in j3.code
    assert ptp.code and '; PTP PR2' in ptp.code
    assert p.code.index('; PR1 = XP1') < p.code.index('; PR1.Z =') < p.code.index('; LIN PR1')
    assert p.code.index('; PR2 = XP2') < p.code.index('; PR2.A3 =') < p.code.index('; PTP PR2')
    assert 'TODO_UNSUPPORTED_PR' not in p.report()
    for text in ('PR[3,3]=100', 'L PR[3] 300mm/sec FINE'):
        assert 'TODO_MISSING_PR' in tags(row(p, text))
        assert row(p, text).code is None
    assert all(i.operation.source_text == SAMPLE.splitlines()[i.operation.source_line-1] for i in p.instructions)
    for i in (a,z,lin,b,j3,ptp):
        assert all(s.lstrip().startswith(';') for s in i.code.splitlines())
    assert 'TODO_PR_LIFETIME' in p.report()
    assert all(s.lstrip().startswith(';') for s in p.code.splitlines()[1:-1])


def test_joint_linear_motion_never_becomes_lin_or_ptp():
    p = preview(source('PR[2]=P[2]\nL PR[2] 200mm/sec FINE'))
    item = p.instructions[-1]
    assert 'ERR_UNSUPPORTED_LIN_AXIS' in tags(item)
    assert item.code is None and '; LIN PR2' not in p.code and '; PTP PR2' not in p.code


@pytest.mark.parametrize('body,error', [
    ('PR[1,3]=100', 'TODO_MISSING_PR'),
    ('IF (R[1]=1),JMP LBL[10]\nPR[1]=P[1]\nLBL[10]', 'TODO_PR_PARTIAL_INIT'),
    ('IF (R[1]=1),JMP LBL[10]\nEND\nLBL[10]\nPR[1]=P[1]', None),
    ('IF (R[1]=1),JMP LBL[10]\nPR[1]=P[1]\nJMP LBL[20]\nLBL[10]\nPR[1]=P[2]\nLBL[20]', 'TODO_PR_TYPE_CONFLICT'),
    ('PR[1]=P[1]\nCALL OTHER', 'TODO_MISSING_PR'),
    ('CALL OTHER\nPR[1]=P[1]', None),
    ('JMP LBL[20]\nLBL[10]\nPR[1]=P[1]\nLBL[20]\nIF (R[1]=1),JMP LBL[10]', 'TODO_PR_PARTIAL_INIT'),
])
def test_shared_analysis_at_each_component_and_motion_use(body, error):
    p = preview(source(body + '\nPR[1,3]=PR[1,3]+50\nL PR[1] 200mm/sec FINE'))
    for item in p.instructions[-2:]:
        assert tags(item).intersection({'TODO_MISSING_PR','TODO_PR_PARTIAL_INIT','TODO_PR_TYPE_CONFLICT'}) == ({error} if error else set())
        assert (item.code is not None) == (error is None)
    assert not re.search(r'(?m)^\s*; (?:GOTO|LBL_\d+:|IF .*THEN)', p.code)


def test_same_type_different_values_keep_both_assignments_and_pr_reference():
    points = SAMPLE.split('/POS')[1].replace('P[2]{', 'P[9]{')
    p3 = re.search(r'P\[1\]\{.*?\};', points, re.S)[0].replace('P[1]', 'P[3]').replace('550.000', '600.000')
    s = source('IF (R[1]=1),JMP LBL[10]\nPR[1]=P[1]\nJMP LBL[20]\nLBL[10]\nPR[1]=P[3]\nLBL[20]\nL PR[1] 200mm/sec FINE')
    s = s.split('/POS')[0] + '/POS' + points.replace('/END', p3+'\n/END')
    p = preview(s)
    assert '; PR1 = XP1' in p.code and '; PR1 = XP3' in p.code
    assert '; LIN PR1' in p.code and '; LIN XP1' not in p.code and '; LIN XP3' not in p.code


def test_pr_to_pr_copy_uses_the_source_type_without_hoisting():
    p = preview(source('PR[1]=P[1]\nPR[4]=PR[1]\nPR[4,3]=PR[4,3]+50\nJ PR[4] 50% FINE'))
    assert '; PR4 = PR1' in p.code and '; DECL E6POS PR4' in p.code
    assert '; PR4.Z = PR4.Z + 50' in p.code and '; PTP PR4' in p.code


@pytest.mark.parametrize('body', ['PR[1,4]=15','PR[1,3]=R[1]','PR[1,3]=PR[2,3]+10'])
def test_unmapped_component_expressions_remain_source_only(body):
    p = preview(source('PR[1]=P[1]\n' + body))
    assert 'TODO_PR_COMPONENT_SEMANTICS' in tags(p.instructions[-1])
    assert p.instructions[-1].code is None and body in p.code


def test_original_unitless_source_is_not_relaxed():
    p = preview(ORIGINAL)
    assert not any(parse_positions(ORIGINAL).values())
    assert 'TODO_MISSING_POS' in p.report() and 'TODO_MISSING_PR' in p.report()
    assert not re.search(r'; (?:DECL E6\w+ PR|(?:LIN|PTP) PR|PR\d+ =)', p.code)


def test_partial_component_does_not_accumulate_into_a_whole_initialization():
    body = '\n'.join(f'PR[1,{i}]=0' for i in range(1,7)) + '\nJ PR[1] 50% FINE'
    p = preview(source(body))
    assert all('TODO_MISSING_PR' in tags(i) and i.code is None for i in p.instructions)


def test_offsets_are_still_source_only_even_when_pr_is_known():
    s = source('PR[1]=P[1]\nL P[1] 200mm/sec FINE Offset,PR[1]\nL PR[1] 200mm/sec FINE Tool_Offset,PR[1]')
    p = preview(s)
    assert all('TODO_UNSUPPORTED_OFFSET' in tags(i) and i.code is None for i in p.instructions[-2:])
    assert '; LIN PR1' not in p.code and 'LIN_REL' not in p.code


def test_pr_draft_download_stays_text_only_with_both_exports_blocked():
    code, report, status = ui.do_convert(SAMPLE, 'FANUC', 'KUKA')
    assert '; PR1 = XP1' in code
    assert '不可部署' in status
    assert ui.download_draft(code, 'KUKA') == 'kuka_DRAFT.txt'
    check = ui.check_target_for_ui(code, 'KUKA')
    assert check[3] is None and not check[4]['interactive']
    assert ui.export_template(code, 'KUKA', (ui._document.document_id,ui._document.revision)) is None
    assert ui.export_script(code, 'KUKA') is None
    assert 'TODO_CALIBRATION_DATA' in report and 'TODO_PTP_SPEED' in report
    assert not re.search(r'(?m)^\s*(?:DECL|LIN|PTP|\$TOOL|\$BASE|\$VEL|PR\d+\s*=)', code)
    assert not re.search(r'\b(?:S|T|A[1-6])\s*=\s*[-+]?\d', code)
