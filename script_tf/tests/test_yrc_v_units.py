"""The source file and target draft have independent, per-call V units."""
from pathlib import Path
import re

import pytest

from brands.yaskawa.parser import YaskawaParser
from core.converter import Converter, ConversionBlocked
from core.registry import BrandRegistry

ROOT = Path(__file__).resolve().parents[1]
JOB = (ROOT / 'tests/fixtures/yaskawa/base_cartesian.JBI').read_text(encoding='utf8').replace('V=50.0', 'V=500.0')
PR = (ROOT.parent / 'examples/FANUC/SAMPLE_PR_V11_STD.ls').read_text(encoding='utf8')
P = '/MN\nL P[1] 500mm/sec FINE ; ! original\n/END'


@pytest.fixture(scope='module')
def converter():
    registry = BrandRegistry()
    registry.load_all()
    return Converter(registry)


def test_source_default_keeps_motion_without_unit(converter):
    program = YaskawaParser().parse(JOB)
    linear = program.actions[3]
    assert linear.velocity is linear.velocity_percent is None
    assert linear.source_context.speed_text == 'V=500.0'
    assert linear.source_line == 22 and linear.source_text == 'MOVL C00001 V=500.0'
    preview = converter.preview(JOB, 'YASKAWA', 'ABB')
    draft = converter.code_preview(JOB, 'YASKAWA', 'ABB')
    assert 'MoveL' in draft.code
    for report in (preview.report(), draft.report()):
        assert '速度單位待確認' in report and 'L22' in report and 'V=500.0' in report
        assert 'V 線速度 mm/s' not in report


@pytest.mark.parametrize('unit,raw', [('mm/s','500.0'), ('cm/min','3000')])
def test_source_explicit(converter, unit, raw):
    text = JOB.replace('V=500.0', 'V='+raw)
    parser = YaskawaParser()
    joint, wait, linear, _ = parser.parse(text, source_v_unit=unit).actions[1:]
    assert joint.velocity_percent == 25 and joint.velocity is None
    assert wait.duration == 1000
    assert linear.velocity == 500 and linear.velocity_percent is None
    assert linear.source_context.speed_text == 'V='+raw
    assert parser.parse(text).actions[3].velocity is None
    opts = dict(source_v_unit=unit)
    assert '500 mm/s' in converter.preview(text,'YASKAWA','KUKA',**opts).report()
    assert '500 mm/s' in converter.code_preview(text,'YASKAWA','FANUC',**opts).report()
    with pytest.raises(ConversionBlocked):
        converter.convert(text, 'YASKAWA', 'FANUC', **opts)


@pytest.mark.parametrize('brand,text', [('FANUC', P), ('FANUC', PR),
    ('KUKA','LIN XP2 Vel=0.5 m/s'), ('ABB','MoveL pTest,v500,fine,tool0;')])
def test_target_default_no_numeric_v(converter, brand, text):
    draft = converter.code_preview(text, brand, 'YASKAWA')
    assert 'MOVL' in draft.code and '速度單位待確認' in draft.report()
    assert not re.search(r'\bV=\d', draft.code)
    assert draft.missing


@pytest.mark.parametrize('brand,text,mm,cm', [
    ('FANUC',P,'500.0','3000'), ('FANUC',PR,'200.0','1200'),
    ('KUKA','LIN XP2 Vel=0.5 m/s','500.0','3000'),
    ('ABB','MoveL pTest,v500,fine,tool0;','500.0','3000')])
def test_target_explicit_still_draft(converter, brand, text, mm, cm):
    for unit,value in [('mm/s',mm),('cm/min',cm)]:
        draft = converter.code_preview(text, brand, 'YASKAWA', target_v_unit=unit)
        assert f'V={value} ' in draft.code
        assert unit in draft.report() and '速度單位待確認' not in draft.report()
        assert draft.missing and '不可部署' in draft.label
    assert '速度單位待確認' in converter.code_preview(text,brand,'YASKAWA').report()


def test_units_never_cross_directions(converter):
    draft = converter.code_preview(P,'FANUC','YASKAWA',source_v_unit='mm/s')
    assert '速度單位待確認' in draft.report() and 'V=500' not in draft.code
    draft = converter.code_preview(JOB,'YASKAWA','ABB',target_v_unit='cm/min')
    assert '速度單位待確認' in draft.report()
    unknown = converter.code_preview('MoveL pTest,sUnknown,fine,tool0;', 'ABB','YASKAWA',target_v_unit='mm/s')
    assert 'V=<速度>' in unknown.code


def test_invalid_units_fail_closed(converter):
    with pytest.raises(ValueError, match='mm/s'):
        YaskawaParser().parse(JOB, source_v_unit='YRC1000')
    with pytest.raises(ValueError, match='cm/min'):
        converter.code_preview(P,'FANUC','YASKAWA',target_v_unit='S2C221')
