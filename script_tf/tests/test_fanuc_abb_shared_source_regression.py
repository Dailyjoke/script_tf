"""Freeze ABB text/report before extracting shared FANUC source parsing."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.converter import Converter
from core.registry import BrandRegistry

ROOT = Path(__file__).resolve().parents[2]
BASELINE = json.loads((ROOT / 'script_tf/docs/fanuc_kuka_acceptance/abb_before.json').read_text(encoding='utf-8'))


@pytest.mark.parametrize('record', BASELINE, ids=[r['source'] for r in BASELINE])
def test_abb_source_code_and_report_unchanged(record):
    registry = BrandRegistry()
    registry.load_all()
    path = ROOT / record['source']
    if not path.exists() and path.parent == ROOT / 'examples':
        path = path.parent / 'FANUC' / path.name
    source = path.read_text(encoding='utf-8')
    p = Converter(registry).code_preview(source, 'FANUC', 'ABB')
    for key, value in [('source', source), ('code', p.code), ('report', p.report())]:
        assert hashlib.sha256(value.encode('utf-8')).hexdigest() == record[key + '_sha256']
