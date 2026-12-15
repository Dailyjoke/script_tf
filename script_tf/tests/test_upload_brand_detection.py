"""Regress the actual source-file upload path, not only explicit brand conversion."""
from pathlib import Path

from ui import app as ui

ROOT = Path(__file__).resolve().parents[2]


def test_fanuc_offset_text_upload_detects_native_header():
    fixture = ROOT / 'reference' / 'SAMPLE_OFFSET_V12.LS.txt'
    script, brand, original = ui.on_file_upload_for_ui(str(fixture))
    assert ui.registry.detect_brand_by_extension(fixture.name) is None
    assert brand == 'FANUC'
    assert original['bytes'] == fixture.read_bytes()
    assert script.startswith('/PROG SAMPLE_OFFSET_V12')


def test_native_detection_with_bom_and_short_program():
    source = '\ufeff\r\n /PROG DEMO\r\n/MN\r\n/END\r\n'
    assert ui.registry.detect_brand(source) == 'FANUC'


def test_abb_and_yaskawa_content_detection_still_work():
    for filename, brand in [('abb_sample.mod', 'ABB'), ('yaskawa_sample.JBI', 'YASKAWA')]:
        source = (ROOT / 'examples' / brand / filename).read_text(encoding='utf-8-sig')
        assert ui.registry.detect_brand(source) == brand
