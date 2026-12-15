"""Gradio callbacks, document invalidation and file-local INFORM unit settings."""
from pathlib import Path

import pytest

from ui import app as ui

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT.parent / 'examples/YASKAWA/yaskawa_sample.JBI'
JOB = (ROOT/'tests/fixtures/yaskawa/base_cartesian.JBI').read_text(encoding='utf8').replace('V=50.0','V=3000')
LS = '/MN\nL P[1] 500mm/sec FINE ; ! keep\nWAIT 0.5(sec)\n/END'


@pytest.fixture(autouse=True)
def workspace():
    ui.clear_conversion()
    yield
    ui.clear_conversion()


@pytest.mark.parametrize('source,target', [('FANUC','ABB'),('YASKAWA','ABB'),
                                            ('KUKA','YASKAWA'),('YASKAWA','YASKAWA')])
def test_brand_reset(source,target):
    *_, checked, left, right = ui.reset_workspace()
    assert checked is None
    for item,brand in ((left,source),(right,target)):
        assert ui.v_visibility(brand)['visible'] == (brand == 'YASKAWA')
        assert item == '未知（預設）'


def test_source_settings_and_vj_timer():
    for unit in [ui.V_UNKNOWN,'cm/min','mm/s']:
        output, report, *_ = ui.convert_for_ui(JOB,'YASKAWA','FANUC',None,unit,'cm/min')
        code = output['value']
        assert 'MOVL C00001 V=3000' in report and 'L22' in report
        assert 'VJ=25.00' in report and 'VJ 百分比' in report and 'WAIT 1(sec)' in code
        assert {ui.V_UNKNOWN:'速度單位待確認','cm/min':'換算 500 mm/s','mm/s':'換算 3000 mm/s'}[unit] in report
        assert ui.export_script(code,'FANUC') is None


@pytest.mark.parametrize('unit,speed', [(ui.V_UNKNOWN,'<速度>'),('mm/s','500.0'),('cm/min','3000')])
def test_target_settings_and_pending_diff(unit,speed):
    output, report, *_ = ui.convert_for_ui(LS,'FANUC','YASKAWA',None,'mm/s',unit)
    code = output['value']
    assert f'V={speed} ' in code and '! keep' in code and 'TIMER T=0.50' in code
    assert ('速度單位待確認' in report) == (unit == ui.V_UNKNOWN)
    assert ui.export_script(code,'YASKAWA') is None
    anchor = code.splitlines().index('NOP')+1
    assert ui.chat_respond(f'在第 {anchor} 行後加等待 1 秒', [], code,'YASKAWA')[3]
    result = ui.invalidate_v_unit()
    assert result[0]['value'] == '' and '舊草稿已失效' in result[2]
    assert not result[7]['visible'] and not result[8] and result[9] is None
    assert not result[10]['visible'] and ui._last_action is None
    assert '無待確認' in ui.apply_pending_action(code,'YASKAWA')[1]
    assert ui.download_draft(code,'YASKAWA') is None


def test_checked_wait_and_download_are_revoked():
    code = ui.do_convert('DELAY 1000','RUBY','YASKAWA',target_v_unit='mm/s')[0]
    token = ui.check_target_for_ui(code,'YASKAWA')[3]
    assert token and ui.export_script(code,'YASKAWA')
    ui.invalidate_v_unit()
    assert ui.export_template(code,'YASKAWA',token) is None
    assert ui.export_script(code,'YASKAWA') is None
    newer = ui.do_convert('DELAY 1000','RUBY','YASKAWA',target_v_unit='cm/min')[0]
    assert ui.export_template(newer,'YASKAWA',token) is None


def test_identical_reupload_and_same_brand_original(tmp_path):
    for name in ['a.JBI','b.JBI']:
        path = tmp_path/name
        path.write_bytes(SAMPLE.read_bytes())
        loaded = ui.upload_for_workspace(str(path))
        assert loaded[-1] == loaded[-2] == ui.V_UNKNOWN
        assert ui._document is None
        text, brand, original = loaded[:3]
        output, report, *_ = ui.convert_for_ui(text,brand,brand,original,'mm/s','cm/min')
        assert report == '無修改' and output['value'] == text
        download = Path(ui.download_original(text,brand))
        assert download.name == name and download.read_bytes() == SAMPLE.read_bytes()


def test_hidden_units_cannot_affect_other_routes():
    expected = ui.do_convert(LS,'FANUC','KUKA')
    assert ui.do_convert(LS,'FANUC','KUKA',None,'mm/s','cm/min') == expected


def test_clear_target_resets_target_unit_and_drops_document():
    code = ui.do_convert(LS,'FANUC','YASKAWA',target_v_unit='mm/s')[0]
    assert ui.target_input_for_ui(code+' ', 'YASKAWA')[-1] == ui.gr.skip()
    assert ui.target_input_for_ui('', 'YASKAWA')[-1] == ui.V_UNKNOWN
    assert ui._document is None and ui.download_draft(code,'YASKAWA') is None
