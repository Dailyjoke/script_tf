"""Stage 2 acceptance through the public preview and UI callbacks."""
from pathlib import Path
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'script_tf'))
from ui import app as ui


def preview(name):
    source = (ROOT / 'examples' / 'FANUC' / name).read_text(encoding='utf-8-sig')
    return ui.assistant.converter.code_preview(source, 'FANUC', 'YASKAWA')


def test_mixed_pos_is_classified_without_inventing_target_points():
    result = preview('SAMPLE_POS_CHECK.ls')
    assert len(result.instructions) == 4
    assert [i.operation.source_line for i in result.instructions] == [22, 23, 24, 25]
    assert '/ATTR OWNER' in result.code
    assert re.search(r"/POS P\[1\].*Joint", result.code)
    assert re.search(r"/POS P\[2\].*Cartesian", result.code)
    assert 'TODO_PULSE_CONVERSION' in result.report()
    assert 'TODO_RCONF' in result.report()
    assert re.search(r"(?m)^///NPOS 0,0,0,0,0,0$", result.code)
    assert not re.search(r"(?m)^C\d+\s*=|^///(?:PULSE|RECTAN|RCONF|TOOL|POSTYPE|FRAME)\b", result.code)
    assert [i.operation.source_point for i in result.instructions[2:]] == ['P[1]', 'P[2]']


def test_pick_place_is_a_non_deployable_job_with_ordered_intent():
    result = preview('fanuc_sample.ls')
    assert result.code.startswith("' DRAFT ONLY")
    assert all(part in result.code for part in ('/JOB', '//NAME PICK_PLACE', '//POS', '//INST', 'NOP', 'END'))
    assert len(result.instructions) == 15
    assert [i.target_instruction for i in result.instructions] == [
        'TOOL','FRAME','MOVJ','MOVL','MOVL','DOUT','TIMER','WAIT IN#',
        'MOVL','MOVJ','MOVL','DOUT','TIMER','MOVL','MOVJ',
    ]
    assert result.code.count('MOVJ C00000') == 2
    assert result.code.count('V=<速度>') == 5 and '速度單位待確認' in result.report()
    known = ui.assistant.converter.code_preview(
        (ROOT / 'examples/FANUC/fanuc_sample.ls').read_text(encoding='utf-8-sig'),
        'FANUC', 'YASKAWA', target_v_unit='mm/s')
    assert 'V=500.0' in known.code and 'V=200.0 PL=<待確認>' in known.code and 'PL=0' not in known.code
    assert 'VJ=<待確認>' in result.code and 'PL=<待確認>' in result.code
    assert all(marker in result.report() for marker in (
        'TODO_MISSING_POS','TODO_IO_MAPPING','TODO_CALIBRATION_DATA','TODO_SPEED_UNIT','TODO_APPROXIMATION'
    ))
    assert not re.search(r'(?m)^(?:MOV[JL]|DOUT|WAIT)\b', result.code)


@pytest.mark.parametrize('name', ['fanuc_sample.ls', 'SAMPLE_POS_CHECK.ls'])
def test_stage2_stays_a_downloadable_draft_only(name, monkeypatch):
    source = (ROOT / 'examples' / 'FANUC' / name).read_text(encoding='utf-8-sig')
    monkeypatch.setattr(ui, '_write_download', lambda filename, content: filename)
    ui.clear_conversion()
    try:
        code, report, status = ui.do_convert(source, 'FANUC', 'YASKAWA')
        assert '不可部署' in status
        assert 'TODO_YRC_VALIDATION' in report
        assert ui.check_target_for_ui(code, 'YASKAWA')[3] is None
        assert ui.export_template(code, 'YASKAWA') is None
        assert ui.export_script(code, 'YASKAWA') is None
        assert ui.download_draft(code, 'YASKAWA') == 'yaskawa_DRAFT.txt'
    finally:
        ui.clear_conversion()
