"""Offline contract for FANUC PR[] → Yaskawa text, not native JBI execution."""
from pathlib import Path
import re

import pytest

from ui import app as ui

RAW_SAMPLE = (Path(__file__).resolve().parents[2] / 'examples/FANUC/SAMPLE_PR_V11.ls').read_text(encoding='utf-8-sig')
_MN, _POS = RAW_SAMPLE.split('/POS', 1)
# The research sample omits units; derived fixture uses the units explicitly
# documented for these particular points. Never infer missing units in production.
SAMPLE = _MN + '/POS' + re.sub(
    r'\b(J[1-6]|[XYZWPR])=([-+]?\d+(?:\.\d+)?)(?=\s*[,}])',
    lambda m: f"{m[0]} {'mm' if m[1] in ('X', 'Y', 'Z') else 'deg'}", _POS,
)


def candidates(code):
    return [m[1] for line in code.splitlines()
            if (m := re.fullmatch(r"' (SET P.*|GETE .*|ADD .*|SUB .*|SETE .*|MOV[JL] P.*)", line))]


def assert_draft_only(code, report, status, monkeypatch):
    monkeypatch.setattr(ui, '_write_download', lambda filename, content: filename)
    assert '不可部署' in status and 'TODO_YRC_VALIDATION' in report
    assert '///NPOS 0,0,0,0,0,0' in code
    assert [line for line in code.splitlines() if not line.startswith(("'", '/'))] == ['NOP', 'END']
    check = ui.check_target_for_ui(code, 'YASKAWA')
    assert check[3] is None and check[4]['interactive'] is False
    assert ui.export_template(code, 'YASKAWA', check[3]) is None
    assert ui.export_script(code, 'YASKAWA') is None
    assert ui.download_draft(code, 'YASKAWA') == 'yaskawa_DRAFT.txt'


def test_sample_cartesian_reset_and_joint_and_uninitialized_guards(monkeypatch):
    code, report, status = ui.do_convert(SAMPLE, 'FANUC', 'YASKAWA')
    commands = candidates(code)
    reset, read, add, write, motion = commands
    work, base = reset.split()[1:]
    assert work != base
    assert re.search(rf"(?m)^' {base} .*P\[1\].*Z=300(?:\.0+)? mm", code)
    assert read == f'GETE D001 {work} (3)'
    assert add == 'ADD D001 50000'
    assert write == f'SETE {work} (3) D001'
    assert motion == f'MOVL {work} V=<速度> PL=<待確認>'
    assert '速度單位待確認' in report
    known = ui.assistant.converter.code_preview(SAMPLE, 'FANUC', 'YASKAWA', target_v_unit='mm/s')
    assert f'MOVL {work} V=200.0 PL=<待確認>' in candidates(known.code)
    assert all(tag in report for tag in ('TODO_RCONF', 'TODO_CALIBRATION_DATA', 'TODO_PULSE_CONVERSION', 'TODO_MISSING_PR'))
    for line, tag in [(9, 'TODO_PULSE_CONVERSION'), (10, 'TODO_PULSE_CONVERSION'),
                      (11, 'TODO_PULSE_CONVERSION'), (13, 'TODO_MISSING_PR'), (14, 'TODO_MISSING_PR')]:
        assert re.search(rf"(?m)^' L{line} .*{tag}", code)

    # Interpret the emitted commented instruction sequence against a hypothetical
    # initialized Cartesian baseline. Keep working storage between both runs.
    z = {base: 300_000, work: 700_000}
    results = []
    for _ in range(2):
        for row in commands[:4]:
            op, a, b, *_ = row.split()
            if op == 'SET':
                z[a] = z[b]
            elif op == 'GETE':
                value = z[b]
            elif op == 'ADD':
                value += int(b)
            elif op == 'SETE':
                z[a] = value
        results.append(z[work])
    assert results == [350_000, 350_000] and z[base] == 300_000
    assert_draft_only(code, report, status, monkeypatch)


@pytest.mark.parametrize('body,error', [
    pytest.param('IF (R[1]=1),JMP LBL[10]\nPR[1]=P[1]\nLBL[10]', 'TODO_PR_PARTIAL_INIT', id='partial'),
    pytest.param('IF (R[1]=1),JMP LBL[10]\nEND\nLBL[10]\nPR[1]=P[1]', None, id='early_exit'),
    pytest.param('IF (R[1]=1),JMP LBL[10]\nPR[1]=P[1]\nJMP LBL[20]\nLBL[10]\nPR[1]=P[2]\nLBL[20]',
                 'TODO_PR_TYPE_CONFLICT', id='conflict'),
])
def test_pr_flow_diagnostics_without_emitting_jumps(body, error, monkeypatch):
    source = '/PROG PR_CHECK\n/MN\n' + body + '\nPR[1,3]=PR[1,3]+50\nL PR[1] 200mm/sec FINE\n'
    source += SAMPLE[SAMPLE.index('/POS'):]
    code, report, status = ui.do_convert(source, 'FANUC', 'YASKAWA')
    result = ui.assistant.converter.code_preview(source, 'FANUC', 'YASKAWA')
    for item in result.instructions[-2:]:
        tags = {issue.split()[0] for issue in item.missing}
        assert tags.intersection({'TODO_MISSING_PR', 'TODO_PR_PARTIAL_INIT', 'TODO_PR_TYPE_CONFLICT'}) == ({error} if error else set())
    assert bool([line for line in candidates(code) if line.startswith(('GETE ', 'SETE ', 'MOVL '))]) == (error is None)
    assert 'TODO_UNSUPPORTED_CONTROL_FLOW' in report and 'JUMP *' not in code
    assert_draft_only(code, report, status, monkeypatch)



def test_original_compact_sample_without_units_remains_blocked(monkeypatch):
    code, report, status = ui.do_convert(RAW_SAMPLE, 'FANUC', 'YASKAWA')
    assert 'TODO_MISSING_POS' in report
    assert not candidates(code)
    assert_draft_only(code, report, status, monkeypatch)
