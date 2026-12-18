"""Executable acceptance tables from reference/預期格式.md, not product fixtures."""
import re
from pathlib import Path
from unittest.mock import Mock

import pytest

from core.converter import Converter
from core.ir import TeachingType
from core.registry import BrandRegistry
from ui import app as ui

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = {'ABB': 'abb_sample.mod', 'FANUC': 'fanuc_sample.ls', 'KUKA': 'kuka_sample.src',
           'RUBY': 'ruby_sample.script', 'YASKAWA': 'yaskawa_sample.JBI'}


def spec_cases():
    cases = []
    pair, lines = None, []
    for row in (ROOT / 'reference/預期格式.md').read_text(encoding='utf-8').splitlines():
        match = re.fullmatch(r'#### (\w+) → (\w+)', row)
        if match:
            if pair:
                cases.append((*pair, '\n'.join(lines)))
            pair, lines = match.groups(), []
        elif pair and re.match(r'\|\s*\d+\s*\|', row):
            cells = row.split('|')
            target = cells[-2].strip()
            if target.startswith('`'):
                lines.append(target.strip('`'))
    if pair:
        cases.append((*pair, '\n'.join(lines)))
    return cases


@pytest.mark.parametrize('source,target,expected', spec_cases())
def test_all_twenty_cross_brand_drafts_match_reviewed_spec(source, target, expected):
    text = (ROOT / 'examples' / source / SAMPLES[source]).read_text(encoding='utf-8')
    output, report, status = ui.do_convert(text, source, target)
    prefixes = {'ABB': '!', 'FANUC': '!', 'KUKA': ';', 'RUBY': '//', 'YASKAWA': "'"}
    rows = output.splitlines()
    fanuc_abb = source == 'FANUC' and target == 'ABB'
    fanuc_kuka = source == 'FANUC' and target == 'KUKA'
    fanuc_yaskawa = source == 'FANUC' and target == 'YASKAWA'
    if target == 'ABB':
        assert re.fullmatch(r'MODULE [A-Za-z][A-Za-z0-9_]*', rows[0])
        if fanuc_abb:
            assert rows[0] == 'MODULE PICK_PLACE_DRAFT'
            start = rows.index('    PROC PICK_PLACE()') + 1
        else:
            assert rows[1] == '    PROC main()'
            start = 2
        assert rows[-2:] == ['    ENDPROC', 'ENDMODULE']
        assert all(row.startswith('        ') for row in rows[start:-2])
        rows = rows[start:-2]
    elif target == 'KUKA':
        assert re.fullmatch(r'DEF [A-Za-z][A-Za-z0-9_]*\(\)', rows[0])
        assert rows[-1] == 'END' and all(row.startswith('    ') for row in rows[1:-1])
        rows = rows[1:-1]
    comments = [row.strip()[len(prefixes[target]):].strip() for row in rows if row.lstrip().startswith(prefixes[target])]
    source_comments = [row.lstrip()[len(prefixes[source]):].strip() for row in text.splitlines()
                       if row.lstrip().startswith(prefixes[source])]
    if fanuc_abb or fanuc_kuka or fanuc_yaskawa:
        assert [row for row in comments if row in source_comments] == source_comments
    else:
        annotations = [row for row in comments if re.match(r'L\d+ TODO_APPROXIMATION ', row)]
        assert all('待映射' in row for row in annotations)
        assert [row for row in comments if row not in annotations] == source_comments
    code_rows = [row.strip() for row in rows if not row.lstrip().startswith(prefixes[target])]
    if fanuc_abb:
        # The later FANUC_to_ABB specification supersedes this table's
        # generic untyped movement placeholders for this direction only.
        assert code_rows == ['WaitTime 0.5;', 'WaitTime 0.3;']
        assert len(re.findall(r'! L\d+ TODO_MISSING_POS\b', output)) == 8
        assert '! MoveJ/MoveAbsJ p1' in output
        assert '! SetDO TODO_DO_1,1;' in output
    elif fanuc_kuka:
        # Sections 013–015/019–020 and the user's commented draft supersede
        # the old generic LIN/PTP placeholders for this direction only.
        assert code_rows == ['WAIT SEC 0.5', 'WAIT SEC 0.3']
        assert output.count('; $VEL.CP = 0.50') == 2
        assert len(re.findall(r'; (?:PTP|LIN) XP\d+', output)) == 8
    elif fanuc_yaskawa:
        # Stage 2 supersedes the generic Yaskawa preview in the original table.
        # No target points, movement, waits or I/O may become executable.
        assert rows[0] == "' DRAFT ONLY - NOT DEPLOYABLE"
        assert code_rows == [
            '/JOB', '//NAME PICK_PLACE', '//POS', '///NPOS 0,0,0,0,0,0',
            '//INST', 'NOP', 'END',
        ]
        assert rows[-1] == 'END'
        assert len([row for row in comments if row.startswith(('MOVJ ', 'MOVL '))]) == 8
        assert sum(row.startswith('MOVJ C00000 ') for row in comments) == 2
        assert [row for row in comments if row.startswith(('DOUT ', 'TIMER ', 'WAIT '))] == [
            'DOUT OT#(<DO[1]映射>) ON', 'TIMER T=0.50', 'WAIT IN#(<DI[1]映射>)=ON',
            'DOUT OT#(<DO[1]映射>) OFF', 'TIMER T=0.30',
        ]
        assert 'TODO_MISSING_POS' in report and 'TODO_YRC_VALIDATION' in report
        assert '不可部署' in status
    else:
        assert '\n'.join(code_rows) == expected
    assert '程式碼草稿' in status
    assert '<' in output and '待映射' in report and '已轉換' in report
    assert '/PROG' not in output and '<<<' not in output
    assert ui.export_script(output, target) is None
    preview = ui.assistant.converter.code_preview(text, source, target)
    assert [i.operation.source_line for i in preview.instructions] == sorted(i.operation.source_line for i in preview.instructions)
    for item in preview.instructions:
        assert item.operation.source_text == text.splitlines()[item.operation.source_line - 1]
        assert f'L{item.operation.source_line} → {target} {item.target_instruction}：{item.status}' in report
        assert item.operation.source_text.strip() in report
    if source == 'KUKA':
        assert len(code_rows) == 5
        assert 'BAS (#INITMOV, 0 )' in report and '未支援' in report
    if source == 'YASKAWA':
        assert len(code_rows) == 10
        assert not any(i.operation.kind in {'set_output', 'wait_input'} for i in preview.instructions)


@pytest.mark.parametrize('brand', SAMPLES)
@pytest.mark.parametrize('encoding,bom', [('utf-8', True), ('cp950', False), ('utf-16', False)])
def test_same_brand_download_preserves_original_bytes_without_parser_or_ai(brand, encoding, bom, tmp_path, monkeypatch):
    text = '未知指令  \r\nCUSTOM <值>\r\n\r\n末行  '
    raw = (b'\xef\xbb\xbf' if bom else b'') + text.encode(encoding)
    path = tmp_path / SAMPLES[brand]
    path.write_bytes(raw)
    script, _, original = ui.on_file_upload_for_ui(str(path))
    monkeypatch.setattr(ui.registry.get(brand).parser, 'parse', Mock(side_effect=AssertionError('must bypass parser')))
    monkeypatch.setattr(ui.assistant, 'chat', Mock(side_effect=AssertionError('must bypass AI')))
    output, report, status = ui.do_convert(script, brand, brand, original)
    assert output == text and report == status == '無修改'
    exported = Path(ui.download_original(output, brand))
    assert exported.name == path.name and exported.read_bytes() == raw
    output, _, _ = ui.do_convert(script.replace('\r\n', '\n'), brand, brand, original)
    assert Path(ui.download_original(output, brand)).read_bytes() == raw
    assert ui.assistant.converter.code_preview(text, brand, brand).report() == '無修改'
    assert ui.assistant.converter.convert(text, brand, brand).target_script == text
    ui.clear_conversion()
    assert ui.export_script(output, brand) is None


@pytest.mark.parametrize('brand', SAMPLES)
def test_same_brand_sample_and_pasted_bom_are_verbatim(brand):
    for text in [(ROOT / 'examples' / brand / SAMPLES[brand]).read_text(encoding='utf-8'), '\ufeff未支援  \r\n\r\n']:
        output, report, status = ui.do_convert(text, brand, brand)
        assert output == text and report == status == '無修改'


@pytest.mark.parametrize('source,text,signal', [
    ('ABB', 'SetDO doGripper,0;', 'doGripper'),
    ('FANUC', 'DO[7]=OFF', 'DO[7]'),
    ('RUBY', 'IO OUT1[0]=OFF', 'OUT1[0]'),
])
def test_kuka_off_is_false_without_truthy_string_conversion(source, text, signal):
    output, report, _ = ui.do_convert(text, source, 'KUKA')
    if source == 'FANUC':
        rows = output.splitlines()
        assert rows[0] == 'DEF MAIN_DRAFT()' and rows[-1] == 'END'
        assert f'    ; $OUT[<{signal}映射>] = FALSE' in rows
        assert all(row.lstrip().startswith(';') for row in rows[1:-1])
    else:
        assert output.splitlines() == ['DEF MAIN()', f'    $OUT[<輸出:{signal}>]=FALSE', 'END']
    assert 'TRUE' not in output and '待映射' in report


def test_iruby_pose_and_axis_are_distinct_drafts():
    r = BrandRegistry()
    r.load_all()
    p = r.get('ABB').parser.parse('MoveJ pose1,v100,fine,tool0;\nMoveAbsJ axis1,v100,fine,tool0;')
    assert [a.target.teaching_type for a in p.actions] == [TeachingType.POSE, TeachingType.AXIS]
    preview = Converter(r).code_preview('MoveJ pose1,v100,fine,tool0;\nMoveAbsJ axis1,v100,fine,tool0;', 'ABB', 'RUBY')
    assert preview.code.splitlines() == ['MOVE_POINT <Pose點:pose1> VEL=<速度>', 'MOVE_JOINT <Axis點:axis1> VEL=<速度>']
    assert 'Pose 優先' in preview.report() and '待映射' in preview.report()


def test_iruby_v406_input_and_legacy_input_keep_directions_and_false():
    r = BrandRegistry()
    r.load_all()
    p = r.get('RUBY').parser.parse('SET O15=OFF\nWAITFOR I7==OFF\nIO OUT1[0]=OFF\nWAITFOR IN1[0]==OFF')
    assert len(p.actions) == 4 and all(a.value is False for a in p.actions)
    preview = Converter(r).code_preview('SET O15=OFF\nWAITFOR I7==OFF', 'RUBY', 'FANUC')
    assert preview.code == 'DO[<輸出:O15>]=OFF ;\nWAIT DI[<輸入:I7>]=OFF ;'


def test_relative_and_circle_stay_unsupported_without_fake_target_lines():
    output, report, _ = ui.do_convert('MOVE_POINT_REL TX=10\nMOVE_CIRCLE P1 P2 THETA=120 CONT=20\nDELAY 300', 'RUBY', 'FANUC')
    assert output == 'WAIT 0.3(sec) ;'
    assert 'THETA=120' in report and 'CONT=20' in report and report.count('：未支援') == 2


def test_original_bytes_are_not_reused_after_source_edit(tmp_path):
    path = tmp_path / 'test.src'
    path.write_bytes(b'\xef\xbb\xbfUNKNOWN\r\n')
    script, _, original = ui.on_file_upload_for_ui(str(path))
    output, _, _ = ui.do_convert(script + 'edited', 'KUKA', 'KUKA', original)
    assert Path(ui.download_original(output, 'KUKA')).read_bytes() == output.encode('utf-8')
    ui.clear_conversion()
    assert ui.export_script(output, 'KUKA') is None


def test_code_component_preserves_whitespace_through_both_ui_columns(monkeypatch, tmp_path):
    monkeypatch.setattr(ui.assistant, 'check_ollama', lambda: False)
    app = ui.build_ui()
    codes = [b for b in app.blocks.values() if isinstance(b, ui.VerbatimCode)]
    assert len(codes) == 2 and all(b.get_block_name() == 'code' for b in codes)
    text = '\ufeff  非 ASCII\r\nUNKNOWN  \r\n\r\n'
    original = tmp_path / 'sample.src'
    original.write_bytes(text.encode('utf-8'))
    source, brand, raw_file = ui.on_file_upload_for_ui(str(original))
    source = codes[0].preprocess(codes[0].postprocess(source))
    result, report, status, _, button, draft_button, formal_button = ui.convert_for_ui(source, brand, brand, raw_file)
    assert codes[1].postprocess(result['value']) == source
    assert report == status == '無修改' and button['value'] == '下載原檔'
    assert draft_button['interactive'] is False and formal_button['interactive'] is False
    assert Path(ui.download_original(source, brand)).read_bytes() == original.read_bytes()
    download = ui.original_for_ui(source, brand)
    assert download['visible'] is True and Path(download['value']).read_bytes() == original.read_bytes()
    ui.clear_conversion()
    assert ui.original_for_ui(source, brand)['visible'] is False
    assert codes[0].postprocess(text) == text and codes[1].postprocess(text) == text


@pytest.mark.parametrize('source,script', [('ABB', 'WaitTime durationVar;'), ('FANUC', 'WAIT R[1](sec)'),
                                         ('KUKA', 'WAIT SEC timeVar'), ('RUBY', 'DELAY V1')])
def test_unknown_wait_duration_does_not_become_a_successful_zero(source, script):
    output, report, _ = ui.do_convert(script, source, 'YASKAWA')
    assert output == '' and '未支援' in report and 'L1' in report
    assert ui.export_script(output, 'YASKAWA') is None
