"""Capture section 029's actual 6×3 UI results, without a controller/browser.

python -X utf8 script_tf/scripts/check_stage1_preview.py before|after
Existing before evidence is never overwritten.
"""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'script_tf'))
from ui import app as ui

SOURCES = {
    'PICK_PLACE': 'examples/FANUC/fanuc_sample.ls',
    'MIXED_POS': 'examples/FANUC/SAMPLE_POS_CHECK.ls',
    'PR_CHAT': 'examples/FANUC/SAMPLE_PR_V11.ls',
    'PR_ARCHIVED': 'script_tf/docs/fanuc_abb_acceptance/v11_008_SYNTHETIC.source.txt',
    'OFFSET': 'reference/SAMPLE_OFFSET_V12.LS.txt',
    'JMP': 'script_tf/docs/fanuc_abb_acceptance/v13_011_SYNTHETIC.source.txt',
}
TARGETS = ('ABB', 'KUKA', 'YASKAWA')


def capture(phase):
    destination = ROOT / 'script_tf/docs/stage1_acceptance' / phase
    if phase == 'before' and (destination / 'matrix.json').exists():
        raise RuntimeError('The before snapshot already exists; do not replace it.')
    destination.mkdir(parents=True, exist_ok=True)
    rows = []
    writer = ui._write_download
    ui._write_download = lambda filename, content: filename
    try:
        for name, path in SOURCES.items():
            source = (ROOT / path).read_text(encoding='utf-8')
            for target in TARGETS:
                code, report, status = ui.do_convert(source, 'FANUC', target)
                draft = ui.download_draft(code, target)
                check = ui.check_target_for_ui(code, target)
                template = ui.export_template(code, target, check[3])
                formal = ui.export_script(code, target)
                prefix = destination / f'{name}_{target}'
                prefix.with_suffix('.preview.txt').write_text(code, encoding='utf-8')
                prefix.with_suffix('.report.txt').write_text(report, encoding='utf-8')
                prefix.with_suffix('.check.txt').write_text(check[0], encoding='utf-8')
                rows.append({'case': name, 'source': path, 'target': target, 'status': status,
                             'draft': bool(draft), 'check_passed': check[3] is not None,
                             'template': bool(template), 'formal': bool(formal)})
    finally:
        ui._write_download = writer
        ui.clear_conversion()
    (destination / 'matrix.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    if phase == 'after':
        before = destination.parent / 'before'
        old_rows = json.loads((before / 'matrix.json').read_text(encoding='utf-8'))
        assert len(rows) == len(old_rows) == 18
        assert all(not row['template'] and not row['formal'] for row in rows)
        unchanged = 0
        for old, new in zip(old_rows, rows):
            assert (old['case'], old['target']) == (new['case'], new['target'])
            if new['target'] in {'ABB', 'KUKA'}:
                for suffix in ('preview.txt', 'report.txt'):
                    name = f"{new['case']}_{new['target']}.{suffix}"
                    assert (before / name).read_bytes() == (destination / name).read_bytes(), name
                unchanged += 1
        offset = (destination / 'OFFSET_YASKAWA.preview.txt').read_text(encoding='utf-8')
        assert not re.search(r'(?m)^\s*MOV[JL]\b', offset)
        assert len(re.findall(r"(?m)^' L\d+ TODO_YASKAWA_OFFSET", offset)) == 4
        assert not re.search(r'\b(?:SFTON|SFTOF)\b', offset)
        checks = {'abb_kuka_routes_byte_identical': unchanged, 'offset_rows_blocked': 4,
                  'templates_blocked': len(rows), 'formal_exports_blocked': len(rows)}
        (destination / 'checks.json').write_text(json.dumps(checks, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({'phase': phase, 'routes': len(rows), 'drafts': sum(r['draft'] for r in rows),
                      'templates': sum(r['template'] for r in rows), 'formal': sum(r['formal'] for r in rows)}, ensure_ascii=False))
    return rows


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] not in {'before', 'after'}:
        raise SystemExit('Usage: check_stage1_preview.py before|after')
    capture(sys.argv[1])
