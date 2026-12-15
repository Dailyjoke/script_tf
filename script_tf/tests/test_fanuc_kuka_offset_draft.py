"""KUKA v1.2: text-only, single-absolute-LIN pure translation."""
from pathlib import Path
import re

import pytest

from core.fanuc_source import parse_positions
from ui import app as ui


SAMPLE = (Path(__file__).resolve().parents[2] / 'reference/SAMPLE_OFFSET_V12.LS.txt').read_text(encoding='utf-8-sig')


def preview(source=SAMPLE):
    return ui.assistant.converter.code_preview(source, 'FANUC', 'KUKA')


def offset_rows(result):
    return [item for item in result.instructions if re.search(r'\b(?:Offset|Tool_Offset),', item.operation.source_text)]


def test_same_four_cases_and_text_only_export(monkeypatch):
    p = preview()
    cases = offset_rows(p)
    assert [item.operation.source_line for item in cases] == [11, 13, 16, 19]
    for item in cases:
        raw = re.sub(r'^\s*\d+:\s*', '', item.operation.source_text).rstrip('; ').strip()
        assert raw in p.code and f'L{item.operation.source_line}' in p.report()
    points = parse_positions(SAMPLE)
    x, y, z, _, _, _ = points['1'].values
    dx, dy, dz, *_ = points['2'].values
    expected = [(510, 0, 300), (500, 10, 300)]
    for item, tool, endpoint in zip(cases[:2], [False, True], expected):
        n = item.operation.source_line
        nominal, delta, result = f'F_POS_L{n}', f'F_OFF_L{n}', f'F_TGT_L{n}'
        assert f'DECL FRAME {nominal}, {delta}, {result}' in item.code
        assert all(f'{nominal}.{axis} = XP1.{axis}' in item.code for axis in 'XYZABC')
        assert all(f'{delta}.{axis} = PR1.{axis}' in item.code for axis in 'XYZ')
        assert all(f'{delta}.{axis} = 0' in item.code for axis in 'ABC')
        parsed = re.search(rf'{result} = (\w+) : (\w+)', item.code)
        assert parsed.groups() == ((nominal, delta) if tool else (delta, nominal))
        # For this fixture R=90 and P=0, tool X is base +Y, tool Y is base +X.
        assert points['1'].values[3:] == (-180, 0, 90)
        rotated = (dy, dx, -dz) if parsed[1] == nominal else (dx, dy, dz)
        assert tuple(a+b for a,b in zip((x,y,z), rotated)) == endpoint
        assert re.findall(r'(?m)^; LIN (\w+)', item.code) == [result]
        assert all(line.startswith('; ') for line in item.code.splitlines())
        assert any('TODO_OFFSET_FRAME' in x for x in item.missing)
    assert cases[2].code is None and 'ERR_OFFSET_PR_NOT_CARTESIAN' in ' '.join(cases[2].missing)
    assert cases[3].code is None and 'TODO_OFFSET_ROTATION' in ' '.join(cases[3].missing)
    assert not re.search(r'(?m)^\s*(?:DECL|LIN|PTP|\$BASE|\$TOOL)', p.code)
    assert not re.search(r'(?m)^\s*;\s*(?:LIN XP1\b|LIN_REL\b)', p.code)
    assert '$APO' not in p.code
    monkeypatch.setattr(ui, '_write_download', lambda name, content: name)
    code, report, status = ui.do_convert(SAMPLE, 'FANUC', 'KUKA')
    assert code == p.code and '不可部署' in status
    check = ui.check_target_for_ui(code, 'KUKA')
    assert check[3] is None and check[4]['interactive'] is False
    assert ui.export_template(code, 'KUKA', check[3]) is None
    assert ui.export_script(code, 'KUKA') is None
    assert ui.download_draft(code, 'KUKA') == 'kuka_DRAFT.txt'


@pytest.mark.parametrize(('body','tag'), [
    ('','TODO_MISSING_PR'),
    ('IF (R[1]=1),JMP LBL[10]\nPR[1]=P[2]\nLBL[10]\n', 'TODO_PR_PARTIAL_INIT'),
    ('PR[1]=P[2]\nPR[1,6]=R[1]\n','TODO_OFFSET_ROTATION'),
    ('PR[1]=P[2]\nCALL OTHER\n','TODO_MISSING_PR'),
])
def test_no_candidate_when_translation_not_proven(body,tag):
    s = '/PROG GUARD\n/MN\n'+body+'L P[1] 200mm/sec FINE Offset,PR[1]\n/POS'+SAMPLE.split('/POS',1)[1]
    row = offset_rows(preview(s))[0]
    assert row.code is None
    assert tag in ' '.join(row.missing)

