"""Regressions written before the section 026/029 stage-one fixes."""
from dataclasses import replace
from pathlib import Path
import re
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.ir import MoveAction
from ui import app as ui
from scripts.check_stage1_preview import ROOT, SOURCES, TARGETS

OFFSET = (ROOT / SOURCES['OFFSET']).read_text(encoding='utf-8')


@pytest.fixture(autouse=True)
def session(monkeypatch):
    ui.clear_conversion()
    monkeypatch.setattr(ui, '_write_download', lambda filename, content: filename)
    yield
    ui.clear_conversion()


def preview(source):
    return ui.assistant.converter.code_preview(source, 'FANUC', 'YASKAWA')


def test_four_offsets_are_blocked_at_source_parse_and_traceable():
    program = ui.registry.get('FANUC').parser.parse(OFFSET)
    p = preview(OFFSET)
    for line in (11,13,16,19):
        action = next(a for a in program.actions if a.source_line == line)
        assert not isinstance(action, MoveAction), 'offset suffix must not become a plain motion IR'
        item = next(i for i in p.instructions if i.operation.source_line == line)
        assert item.status == '未支援' and item.code is None
        assert 'TODO_YASKAWA_OFFSET' in ' '.join(item.missing)
        assert OFFSET.splitlines()[line-1].strip() in p.code
        assert f'L{line}' in p.code
    assert len(re.findall(r"(?m)^' L\d+ TODO_YASKAWA_OFFSET", p.code)) == 4
    assert not re.search(r'(?m)^\s*MOV[JL]\b', p.code)
    assert not re.search(r'\b(?:SFTON|SFTOF)\b', p.code)
    # A Joint base point is not evidence about an offset PR's representation.
    assert 'ERR_OFFSET_PULSE_P' not in p.report()


@pytest.mark.parametrize('text', [
    '1:L P[1] 200mm/sec FINE Offset,PR[1] ;',
    '  27: l p[1] 200mm/sec fine offset , pr [ 2 ] ; ',
    'J P[1] 50% FINE TOOL_OFFSET,PR[3];',
    ' 3:  J P[1] 50% CNT30 Tool_Offset , PR [ 4 ] ;',
    'L P[1] 200mm/sec FINE\tOffset, PR[5]',
])
def test_offset_case_whitespace_number_and_semicolon(text):
    source = '/PROG CASE\n/MN\n' + text + '\n/END'
    p = preview(source)
    item = next(i for i in p.instructions if i.operation.source_line == 3)
    assert item.operation.source_text == text
    assert item.status == '未支援' and item.code is None
    assert 'TODO_YASKAWA_OFFSET' in p.report() and text.strip() in p.code
    assert not re.search(r'(?m)^\s*MOV[JL]\b', p.code)


def test_comments_do_not_trigger_offsets_and_neighboring_plain_moves_survive():
    source = '''/PROG CASE
/MN
1: ! L P[1] 200mm/sec FINE Offset,PR[1] ;
2: L P[1] 200mm/sec FINE ;
3: L P[1] 200mm/sec FINE Offset,PR[1] ;
4: ! Tool_Offset,PR[2] is a comment ;
5: J P[1] 50% FINE ;
6: L P[1] 200mm/sec FINE ; ! Offset,PR[9] is only a comment
/END'''
    p = preview(source)
    assert [i.operation.source_line for i in p.instructions if i.code and i.target_instruction in {'MOVL','MOVJ'}] == [4,7,8]
    assert sum('TODO_YASKAWA_OFFSET' in ' '.join(i.missing) for i in p.instructions) == 1
    assert 'is a comment' in p.code


@pytest.mark.parametrize('target', TARGETS)
def test_pick_place_semantic_gaps_prevent_templates(target):
    code, _, _ = ui.do_convert((ROOT / SOURCES['PICK_PLACE']).read_text(encoding='utf-8'), 'FANUC', target)
    check = ui.check_target_for_ui(code, target)
    assert check[3] is None and not check[4]['interactive']
    forged = (ui._document.document_id, ui._document.revision)
    assert ui.export_template(code, target, forged) is None
    assert ui.download_draft(code, target)


@pytest.mark.parametrize('target,reason', [('ABB','TODO_REGISTER_LIFETIME'),('KUKA','TODO_UNSUPPORTED_CONTROL_FLOW')])
def test_jump_text_is_not_a_complete_draft(target, reason):
    source = (ROOT / SOURCES['JMP']).read_text(encoding='utf-8')
    code, _, _ = ui.do_convert(source, 'FANUC', target)
    check = ui.check_target_for_ui(code, target)
    assert check[3] is None and not check[4]['interactive']
    assert reason in check[0]
    assert ui.export_template(code, target, (ui._document.document_id, ui._document.revision)) is None


@pytest.mark.parametrize('target', TARGETS)
def test_pure_wait_and_ordinary_todo_comment_can_get_review_only_template(target, monkeypatch):
    code, _, _ = ui.do_convert('! TODO_NOTE <ordinary-note> Offset,PR[1] is documentation\nWAIT 0.5(sec)', 'FANUC', target)
    # Text in the report is never the validation database.
    ui._document = replace(ui._document, base_report='TODO arbitrary text, ERR arbitrary text')
    assert ui.export_template(code, target, (ui._document.document_id, ui._document.revision)) is None, 'client tuple alone is not approval'
    check = ui.check_target_for_ui(code, target)
    assert check[3] is not None and check[4]['interactive'], check[0]
    saved = {}
    monkeypatch.setattr(ui, '_write_download', lambda filename, content: saved.update({filename:content}) or filename)
    name = ui.export_template(code, target, check[3])
    assert name == f'{target.lower()}_TEMPLATE.txt'
    assert '未驗證，不可直接上機' in saved[name].decode('utf-8')


@pytest.mark.parametrize('target,clean', [('ABB','WaitTime 0.5;'),('KUKA','WAIT SEC 0.5'),('YASKAWA','TIMER T=0.5')])
def test_deleting_blocking_text_cannot_clear_conversion_gaps(target, clean):
    source = (ROOT / SOURCES['JMP']).read_text(encoding='utf-8')
    code, _, _ = ui.do_convert(source, 'FANUC', target)
    ui.target_edited(clean, target)
    check = ui.check_target_for_ui(clean, target)
    assert check[3] is None and not check[4]['interactive']
    assert '尚未核對' in check[0]
    assert ui.export_template(clean, target, (ui._document.document_id, ui._document.revision)) is None
    assert ui.download_draft(clean, target)


@pytest.mark.parametrize('target', TARGETS)
def test_edits_invalidate_evidence_and_old_or_forged_passes(target):
    code, _, _ = ui.do_convert('WAIT 0.5(sec)', 'FANUC', target)
    passed = ui.check_target_for_ui(code, target)[3]
    assert passed
    changed = code + '\n' + {'ABB':'! note','KUKA':'; note','YASKAWA':"' note"}[target]
    ui.target_edited(changed, target)
    assert ui.export_template(changed, target, passed) is None
    check = ui.check_target_for_ui(changed, target)
    assert check[3] is None and '尚未核對' in check[0]
    assert ui.export_template(changed, target, (ui._document.document_id, ui._document.revision)) is None
    ui.target_edited(code, target)
    assert ui.check_target_for_ui(code, target)[3] is None
    assert ui.export_template(code, target, passed) is None
    # A new conversion supplies new evidence, not an edit to the old evidence.
    refreshed, _, _ = ui.do_convert('WAIT 0.5(sec)', 'FANUC', target)
    assert ui.export_template(refreshed, target, passed) is None
    fresh_pass = ui.check_target_for_ui(refreshed, target)[3]
    assert fresh_pass and ui.export_template(refreshed, target, fresh_pass)
    assert ui.export_template(refreshed, 'FANUC', fresh_pass) is None


@pytest.mark.parametrize('case', SOURCES)
@pytest.mark.parametrize('target', TARGETS)
def test_section_029_all_18_routes_never_grant_template_or_formal(case, target):
    code, _, _ = ui.do_convert((ROOT / SOURCES[case]).read_text(encoding='utf-8'), 'FANUC', target)
    check = ui.check_target_for_ui(code, target)
    assert check[3] is None
    assert ui.export_template(code, target, (ui._document.document_id, ui._document.revision)) is None
    assert ui.export_script(code, target) is None
    if code:
        assert ui.download_draft(code, target)
