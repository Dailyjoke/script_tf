"""Drafts retain supported instructions with explicit mapping markers."""
import sys
from pathlib import Path
from unittest.mock import Mock
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.code_preview import build_target_code_preview
from core.converter import Converter
from core.ir import IRProgram, MoveAction, Position, RawAction, WaitTimeAction
from core.registry import BrandRegistry

EXAMPLES = Path(__file__).resolve().parents[2] / 'examples'

@pytest.fixture
def registry():
    r = BrandRegistry()
    r.load_all()
    return r

@pytest.mark.parametrize('source,filename,total', [('YASKAWA', 'yaskawa_sample.JBI', 10), ('ABB', 'abb_sample.mod', 13)])
def test_fanuc_shows_supported_drafts_and_traces_every_mapping(registry, source, filename, total):
    text = (EXAMPLES / source / filename).read_text(encoding='utf-8')
    emitter = Mock()
    registry.get('FANUC').emitter = emitter
    converter = Converter(registry)
    preview = converter.code_preview(text, source, 'FANUC')
    assert [i.code for i in preview.instructions if not i.missing] == ['WAIT 0.5(sec) ;', 'WAIT 0.3(sec) ;']
    assert preview.label == f'FANUC 程式碼草稿｜{total}/{total} 條｜不可部署'
    assert len(preview.operations) == total and preview.displayed_count == total
    for forbidden in ('<<<', '來源', 'PREVIEW_ONLY', '/PROG', '/POS', '/END', '不可部署'):
        assert forbidden not in preview.code
    omitted = [item for item in preview.instructions if item.missing]
    assert len(omitted) == total - 2
    report = preview.report()
    assert report.count("-- 此指令無法自動轉換，需人工確認") == total - 2
    assert "需人工確認" not in preview.code
    for item in omitted:
        assert item.missing
        line = item.operation.source_line
        assert item.operation.source_text == text.splitlines()[line - 1]
        assert f'L{line} → FANUC {item.target_instruction}：' in report
        assert all(reason in report for reason in item.missing)
    if source == 'YASKAWA':
        assert [item.operation.source_line for item in omitted] == [33, 34, 35, 41, 42, 43, 47, 48]
        assert [item.target_instruction for item in omitted] == ['J', 'L', 'L', 'L', 'J', 'L', 'L', 'J']
        assert not any(op.kind in {'set_output', 'wait_input'} for op in preview.operations)
    else:
        assert all(f'L{line} → FANUC {instruction}' in report for line, instruction in [(23, 'DO'), (25, 'WAIT DI'), (30, 'DO')])
        assert 'doGripper（輸出）' in report and 'diGripped（輸入）' in report
    emitter.emit.assert_not_called()
    with pytest.raises(ValueError):
        converter.convert(text, source, 'FANUC')
    emitter.emit.assert_not_called()

@pytest.mark.parametrize('source,filename', [('YASKAWA', 'yaskawa_sample.JBI'), ('ABB', 'abb_sample.mod')])
@pytest.mark.parametrize('target,expected', [
    ('FANUC', 'WAIT 0.5(sec) ;\nWAIT 0.3(sec) ;'),
    ('ABB', 'WaitTime 0.5;\nWaitTime 0.3;'),
    ('KUKA', 'WAIT SEC 0.5\nWAIT SEC 0.3'),
    ('RUBY', 'DELAY 500\nDELAY 300'),
    ('YASKAWA', 'TIMER T=0.5\nTIMER T=0.3'),
])
def test_same_pipeline_filters_whole_instructions_for_every_target(registry, source, filename, target, expected):
    preview = Converter(registry).code_preview((EXAMPLES / source / filename).read_text(encoding='utf-8'), source, target)
    if source == target:
        assert preview.code == (EXAMPLES / source / filename).read_text(encoding='utf-8')
        assert preview.report() == '無修改'
        return
    assert '\n'.join(i.code for i in preview.instructions if not i.missing) == expected
    assert sum(op.kind in {'joint', 'linear'} for op in preview.operations) == 8
    assert [op.duration_ms for op in preview.operations if op.kind == 'wait_time'] == [500, 300]

def test_unsupported_combinations_are_explicit(registry):
    with pytest.raises(ValueError, match='尚未支援'):
        Converter(registry).code_preview('WAIT 1.0(sec)', 'FANUC', 'UNKNOWN')
    with pytest.raises(ValueError, match='尚未支援'):
        build_target_code_preview(IRProgram(source_brand='ABB'), 'UR')

def test_unknown_action_is_reported_but_not_rendered():
    p = IRProgram(source_brand='ABB', actions=[RawAction(source_line=7, source_text='CUSTOM', raw_text='CUSTOM')])
    preview = build_target_code_preview(p, 'FANUC')
    assert preview.code == '' and preview.label == 'FANUC 程式碼草稿｜0/1 條｜不可部署'
    assert 'L7 → FANUC 未支援指令' in preview.report()
    assert '-- 此指令無法自動轉換，需人工確認' in preview.report()
    assert preview.missing[0].source_lines == (7,)

def test_abb_waits_and_linear_tcp_speeds_without_joint_percentages(registry):
    p = registry.get('ABB').parser.parse((EXAMPLES / 'ABB' / 'abb_sample.mod').read_text(encoding='utf-8'))
    assert [a.duration for a in p.actions if isinstance(a, WaitTimeAction)] == [500, 300]
    moves = [a for a in p.actions if isinstance(a, MoveAction)]
    assert [a.velocity for a in moves] == [None, 500, 200, 300, None, 200, 500, None]
    assert all(a.velocity_percent is None for a in moves)
    assert [a.source_context.speed_text for a in moves] == [
        'v100', 'v500', 'v200', 'v300', 'v200', 'v200', 'v500', 'v100']

def test_ready_operations_keep_order_around_an_unresolved_instruction():
    p = IRProgram(source_brand='ABB', actions=[
        WaitTimeAction(source_line=1, source_text='WaitTime 1;', duration=1000),
        MoveAction(source_line=2, source_text='MoveL p1,...', target=Position(name='p1')),
        WaitTimeAction(source_line=3, source_text='WaitTime 0.2;', duration=200),
    ])
    preview = build_target_code_preview(p, 'FANUC')
    assert preview.code == 'WAIT 1(sec) ;\nL P[<點:p1>] <速度>mm/sec <停止方式> ;\nWAIT 0.2(sec) ;'
    assert preview.instructions[1].code is not None and preview.instructions[1].missing
    assert 'L2 → FANUC L' in preview.report()


def test_fanuc_to_abb_keeps_comments_next_to_their_instructions(registry):
    text = (EXAMPLES / 'FANUC' / 'fanuc_sample.ls').read_text(encoding='utf-8')
    preview = Converter(registry).code_preview(text, 'FANUC', 'ABB', program_name='ABB_SAMPLE')
    lines = preview.code.splitlines()
    assert lines[0] == 'MODULE PICK_PLACE_DRAFT'
    assert '    PROC PICK_PLACE()' in lines
    assert lines[-2:] == ['    ENDPROC', 'ENDMODULE']
    home = lines.index('        ! 移動到安全位置')
    assert 'TODO_MISSING_POS' in lines[home + 1]
    assert lines[home + 2].startswith('        ! MoveJ/MoveAbsJ p1')
    grip = lines.index('        ! 夾取工件')
    assert 'TODO_IO_MAPPING' in lines[grip + 1]
    assert lines[grip + 2].startswith('        ! SetDO TODO_DO_1,1;')
    assert '[WARNING]' not in preview.code
    assert preview.missing and preview.displayed_count == 13


@pytest.mark.parametrize('target,source,text,instruction,indent', [
    ('ABB', 'RUBY', 'DELAY 1000', 'WaitTime', 8),
    ('KUKA', 'RUBY', 'DELAY 1000', 'WAIT SEC', 4),
    ('FANUC', 'RUBY', 'DELAY 1000', 'WAIT', 2),
    ('YASKAWA', 'RUBY', 'DELAY 1000', 'TIMER', 0),
    ('RUBY', 'FANUC', 'WAIT 1.0(sec)', 'DELAY', 0),
])
def test_native_emit_preserves_brand_indentation(registry, target, source, text, instruction, indent):
    result = Converter(registry).convert(text, source, target, program_name='MAIN')
    lines = result.target_script.splitlines()
    row = next(line for line in lines if line.lstrip().startswith(instruction + ' '))
    assert row.startswith(' ' * indent + instruction + ' ')
    assert result.records[0].target_text == row
    if target == 'ABB':
        assert lines[:2] == ['MODULE MAIN', '    PROC main()']
        assert lines[-2:] == ['    ENDPROC', 'ENDMODULE']
    elif target == 'KUKA':
        assert lines[0] == 'DEF MAIN()' and lines[-1] == 'END'
