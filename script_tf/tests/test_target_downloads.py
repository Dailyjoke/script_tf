"""Independent original/draft/formal downloads and target-line editing."""
from pathlib import Path

import pytest

from ui import app as ui
from ui.target_document import DocumentMode

EXAMPLES = Path(__file__).resolve().parents[2] / 'examples'


@pytest.fixture(autouse=True)
def clean_document():
    ui.clear_conversion()
    yield
    ui.clear_conversion()


def controls():
    return tuple(item['interactive'] for item in ui.download_controls())


def test_fanuc_original_uses_bytes_name_and_no_native_export(tmp_path):
    original = EXAMPLES / 'FANUC' / 'fanuc_sample.ls'
    text, brand, upload = ui.on_file_upload_for_ui(str(original))
    output, report, _ = ui.do_convert(text, brand, brand, upload)
    assert report == '無修改' and controls() == (True, False, False)
    path = Path(ui.download_original(output, brand))
    assert path.name == original.name and path.read_bytes() == original.read_bytes()
    assert ui.download_draft(output, brand) is None and ui.export_script(output, brand) is None


def test_pasted_original_is_txt_and_never_re_emitted():
    text = '\ufeff  未知命令\r\nEND  \r\n\r\n'
    code, report, _ = ui.do_convert(text, 'FANUC', 'FANUC')
    path = Path(ui.download_original(code, 'FANUC'))
    assert path.name == 'original_fanuc.txt' and path.read_bytes() == text.encode('utf-8')
    assert code == text and report == '無修改'


def test_fanuc_to_kuka_draft_edit_download_and_explain(monkeypatch):
    monkeypatch.setattr(ui.assistant, 'chat', lambda *_: pytest.fail('draft must not ask Ollama'))
    source = (EXAMPLES / 'FANUC' / 'fanuc_sample.ls').read_text(encoding='utf-8')
    code, report, _ = ui.do_convert(source, 'FANUC', 'KUKA')
    assert [row.strip() for row in code.splitlines()[1:-1] if not row.lstrip().startswith(';')] == ['WAIT SEC 0.5', 'WAIT SEC 0.3']
    assert controls() == (False, True, False)
    assert ui.export_script(code, 'KUKA') is None
    line = next(i for i, row in enumerate(code.splitlines(), 1) if row.lstrip().startswith('; LIN '))
    chat = ui.chat_respond(f'在第 {line} 行後加等待 1 秒', [], code, 'KUKA')
    assert chat[2]['visible'] is True and f'中欄 KUKA 第 {line} 行' in chat[3]
    assert 'value' not in chat[4] and ui._document.code == code
    update, status, confirm = ui.apply_pending_action(code, 'KUKA')
    edited = update['value']
    expected = code.splitlines()
    expected.insert(line, '    WAIT SEC 1.0')
    assert edited.splitlines() == expected
    assert f'{len(expected)} 條' in status and '不可部署' in status and confirm['visible'] is False
    assert report in ui._document.report() and f'中欄 KUKA 第 {line} 行' in ui._document.report()
    assert controls() == (False, True, False)
    snapshot = ui._document
    reply = ui.chat_respond(f'第 {line} 行在做什麼？', chat[0], edited, 'KUKA')
    assert 'KUKA 註解' in reply[0][-1]['content']
    assert '草稿候選，不會執行' in reply[0][-1]['content']
    assert 'value' not in reply[4] and ui._document == snapshot
    path = Path(ui.download_draft(edited, 'KUKA'))
    assert path.name == 'kuka_DRAFT.txt' and path.read_bytes() == edited.encode('utf-8')
    assert '轉換報告' not in path.read_text(encoding='utf-8')
    assert ui.export_script(edited, 'KUKA') is None
    assert ui.download_original(edited, 'KUKA') is None


@pytest.mark.parametrize('target,command', [('FANUC', 'WAIT 1(sec) ;'), ('ABB', 'WaitTime 1;'),
                                         ('KUKA', 'WAIT SEC 1.0'), ('RUBY', 'DELAY 1000'),
                                         ('YASKAWA', 'TIMER T=1')])
def test_draft_wait_edit_is_shared_across_targets(target, command):
    source = 'MoveL p1,v100,fine,tool0;' if target != 'ABB' else 'MOVE_LINE P1 CONT=10'
    source_brand = 'ABB' if target != 'ABB' else 'RUBY'
    code, _, _ = ui.do_convert(source, source_brand, target)
    rows = code.splitlines()
    line = {'ABB': 3, 'KUKA': 2}.get(target, 1)
    ui.chat_respond(f'在第{line}行後加等待1000毫秒', [], code, target)
    update, _, _ = ui.apply_pending_action(code, target)
    rows.insert(line, ' ' * {'ABB': 8, 'KUKA': 4}.get(target, 0) + command)
    assert update['value'].splitlines() == rows
    assert controls() == (False, True, False)


@pytest.mark.parametrize('prior', ['original', 'draft', 'formal'])
def test_target_edit_invalidates_download_and_formal_authorization(prior):
    if prior == 'original':
        code = ui.do_convert('UNKNOWN\n', 'FANUC', 'FANUC')[0]
        target = 'FANUC'
    elif prior == 'draft':
        code = ui.do_convert('MoveL p1,v100,fine,tool0;', 'ABB', 'KUKA')[0]
        target = 'KUKA'
    else:
        code = ui.do_convert('DELAY 1000', 'RUBY', 'YASKAWA')[0]
        target = 'YASKAWA'
    edited = code + '\n// user review'
    result = ui.target_edited(edited, target)
    assert result[5]['value'] is None and result[5]['visible'] is False
    assert controls() == (prior == 'original', True, False)
    assert ui.export_script(edited, target) is None
    assert ui.export_script(code, target) is None
    assert ui._document.mode == DocumentMode.DRAFT


def test_formal_wait_exports_jbi_until_any_edit_is_applied():
    code, _, _ = ui.do_convert('DELAY 1000', 'RUBY', 'YASKAWA')
    assert controls() == (False, False, False)
    path = Path(ui.export_script(code, 'YASKAWA'))
    assert path.name == 'converted_yaskawa.jbi' and path.read_bytes() == code.encode('utf-8')
    normalized = code.replace('\r\n', '\n')
    assert Path(ui.export_script(normalized, 'YASKAWA')).read_bytes() == code.encode('utf-8')
    line = next(i for i, v in enumerate(code.splitlines(), 1) if v.startswith('TIMER'))
    ui.chat_respond(f'第{line}行後加等待200毫秒', [], code, 'YASKAWA')
    update, _, _ = ui.apply_pending_action(code, 'YASKAWA')
    assert update['value'] != code and controls() == (False, True, False)
    assert ui.export_script(update['value'], 'YASKAWA') is None


def test_empty_preview_has_no_download_or_source_fallback():
    code, report, _ = ui.do_convert('BAS (#INITMOV, 0 )', 'KUKA', 'FANUC')
    assert code == '' and report and controls() == (False, False, False)
    assert ui.download_draft(code, 'FANUC') is None
    assert ui.download_original(code, 'FANUC') is None
    assert ui.export_script(code, 'FANUC') is None


def test_stale_confirmation_does_not_apply_to_changed_target_text():
    code = ui.do_convert('MoveL p1,v100,fine,tool0;', 'ABB', 'KUKA')[0]
    ui.chat_respond('在第1行後加等待1秒', [], code, 'KUKA')
    update, status, _ = ui.apply_pending_action(code + '\nWAIT SEC 0.2', 'KUKA')
    assert 'value' not in update and '已變更' in status
    assert 'WAIT SEC 1.0' not in ui._document.code


@pytest.mark.parametrize('kind', ['original', 'draft', 'formal'])
def test_source_or_target_change_revokes_all_three_permissions(kind):
    if kind == 'original':
        code, _, _ = ui.do_convert('UNKNOWN', 'FANUC', 'FANUC')
        brand = 'FANUC'
    elif kind == 'draft':
        code, _, _ = ui.do_convert('MoveL p1,v100,fine,tool0;', 'ABB', 'KUKA')
        brand = 'KUKA'
    else:
        code, _, _ = ui.do_convert('DELAY 1000', 'RUBY', 'YASKAWA')
        brand = 'YASKAWA'
    ui.clear_conversion()
    assert controls() == (False, False, False)
    assert all(fn(code, brand) is None for fn in (ui.download_original, ui.download_draft, ui.export_script))


def test_txt_download_response_is_attachment_without_changing_bytes(tmp_path):
    from fastapi import FastAPI
    from fastapi.responses import FileResponse
    from fastapi.testclient import TestClient
    from ui.blocks import DownloadHeadersMiddleware
    content = '<點:p1>\r\nWAIT SEC 1.0'.encode('utf-8')
    path = tmp_path / 'sample_DRAFT.txt'
    path.write_bytes(content)
    app = FastAPI()
    app.add_middleware(DownloadHeadersMiddleware)
    @app.get('/gradio_api/file={name}')
    def download(name: str):
        return FileResponse(path, filename=path.name, content_disposition_type='inline')
    @app.get('/not-a-download')
    def other():
        return FileResponse(path, filename=path.name, content_disposition_type='inline')
    with TestClient(app) as client:
        response = client.get('/gradio_api/file=sample_DRAFT.txt')
        assert response.content == content
        assert response.headers['content-disposition'] == 'attachment; filename="sample_DRAFT.txt"'
        assert client.get('/not-a-download').headers['content-disposition'].startswith('inline')


def test_blocks_installs_app_scoped_download_middleware(monkeypatch):
    from ui.blocks import ScriptTFBlocks, DownloadHeadersMiddleware
    monkeypatch.setattr(ui.gr.Blocks, 'launch', lambda self, *a, **kw: kw)
    blocks = ScriptTFBlocks()
    args = blocks.launch(app_kwargs={'docs_url': '/docs'})
    assert args['app_kwargs']['middleware'][0].cls is DownloadHeadersMiddleware
    assert args['app_kwargs']['docs_url'] == '/docs'


def test_replacing_file_with_identical_text_and_brand_still_clears_permissions(tmp_path):
    first = tmp_path / 'first.script'
    second = tmp_path / 'second.script'
    first.write_bytes(b'DELAY 1000')
    second.write_bytes(first.read_bytes())
    text, brand, original = ui.on_file_upload_for_ui(str(first))
    code = ui.do_convert(text, brand, 'YASKAWA', original)[0]
    assert ui.export_script(code, 'YASKAWA') is not None
    result = ui.upload_for_workspace(str(second))
    assert result[0] == text and result[1] == brand
    assert result[3]['value'] == '' and controls() == (False, False, False)
    assert ui.export_script(code, 'YASKAWA') is None


def test_same_brand_offline_delete_and_speed_keep_original(monkeypatch):
    original = EXAMPLES / 'FANUC' / 'fanuc_sample.ls'
    text, brand, upload = ui.on_file_upload_for_ui(str(original))
    code, _, _ = ui.do_convert(text, brand, brand, upload)
    def offline(_):
        raise OSError('test: offline')
    monkeypatch.setattr(ui.assistant, '_ollama_request', offline)
    ask = ui.chat_respond('FANUC 的 CNT 是什麼？', [], code, brand)
    assert '無法取得 Ollama' in ask[0][-1]['content']
    speed = ui.chat_respond('把速度降低 30%', [], code, brand)
    assert speed[2]['visible'] and '350mm/sec CNT50' in speed[3]
    assert ui._document.code == code
    deletion = ui.chat_respond('刪除第 5 行', [], code, brand)
    assert deletion[2]['visible'] and '-UTOOL_NUM=1' in deletion[3]
    assert '移除工具選擇' in deletion[3] and ui._document.code == code
    edited = ui.apply_pending_action(code, brand)[0]['value']
    assert edited.splitlines() == code.splitlines()[:4] + code.splitlines()[5:]
    assert Path(ui.download_original(edited, brand)).read_bytes() == original.read_bytes()
    assert Path(ui.download_draft(edited, brand)).read_bytes() == edited.encode('utf-8')
    assert controls() == (True, True, False)
    assert ui.export_script(edited, brand) is None


def test_target_chat_preserves_followup_and_drops_previous_target(monkeypatch):
    requests = []
    def fake(messages):
        requests.append(messages)
        return '模型回覆'
    monkeypatch.setattr(ui.assistant, '_ollama_request', fake)
    first = ui.chat_respond('你好', [], '', 'FANUC')
    chatbot = ui.gr.Chatbot()
    normalized = chatbot.preprocess(chatbot.postprocess(first[0]))
    assert isinstance(normalized[0]['content'], list)
    ui.chat_respond('那 KUKA 呢？', normalized, '', 'KUKA')
    assert len(requests) == 2
    assert '"target_brand": "KUKA"' in requests[1][0]['content']
    assert [msg['content'] for msg in requests[1][1:]] == ['你好', '模型回覆', '那 KUKA 呢？']


def test_model_draft_proposal_is_validated_and_stale_reply_discarded(monkeypatch):
    source = (EXAMPLES / 'FANUC' / 'fanuc_sample.ls').read_text(encoding='utf-8')
    code, _, _ = ui.do_convert(source, 'FANUC', 'KUKA')
    monkeypatch.setattr(ui.assistant, '_ollama_request',
                        lambda _: '{"action":"delete_lines","params":{"lines":[999]}}')
    result = ui.chat_respond('拿掉不存在的那一行', [], code, 'KUKA')
    assert not result[2]['visible'] and '有效行號' in result[0][-1]['content']

    def stale(_):
        ui.clear_conversion()
        ui.do_convert(source, 'FANUC', 'FANUC')
        ui.do_convert(source, 'FANUC', 'KUKA')
        return '{"action":"delete_lines","params":{"lines":[3]}}'

    monkeypatch.setattr(ui.assistant, '_ollama_request', stale)
    result = ui.chat_respond('先把第三行去掉', [], code, 'KUKA')
    assert not result[2]['visible'] and '已變更' in result[0][-1]['content']
    assert 'value' not in ui.apply_pending_action(code, 'KUKA')[0]


@pytest.mark.parametrize(('source_brand','target_brand','signal','condition','wait_cmd','set_cmd'), [
    ('FANUC', 'FANUC', 'DO[2]', 'DI[1]', 'WAIT DI[1]=ON ;', 'DO[2]=OFF ;'),
    ('KUKA', 'FANUC', 'DO[2]', 'DI[1]', 'WAIT DI[1]=ON ;', 'DO[2]=OFF ;'),
    ('FANUC', 'KUKA', '$OUT[2]', '$IN[1]', 'WAIT FOR $IN[1]==TRUE', '$OUT[2]=FALSE'),
    ('FANUC', 'ABB', 'doGripper', 'diGripped', 'WaitDI diGripped,1;', 'SetDO doGripper,0;'),
    ('FANUC', 'YASKAWA', 'OT#(2)', 'IN#(1)', 'WAIT IN#(1)=ON', 'DOUT OT#(2) OFF'),
    ('FANUC', 'RUBY', 'O2', 'I1', 'WAITFOR I1==ON', 'SET O2=OFF'),
])
def test_target_io_preview_and_apply_offline(source_brand,target_brand,signal,condition,wait_cmd,set_cmd,monkeypatch):
    sample = EXAMPLES / source_brand / {'KUKA': 'kuka_sample.src', 'FANUC': 'fanuc_sample.ls'}[source_brand]
    text, brand, upload = ui.on_file_upload_for_ui(str(sample))
    code, _, _ = ui.do_convert(text, brand, target_brand, upload)
    def offline(_):
        pytest.fail('Explicit I/O edits must not call Ollama')
    monkeypatch.setattr(ui.assistant, '_ollama_request', offline)
    actions = [(f'加等待 {condition}==ON', wait_cmd), (f'加 {signal}=OFF', set_cmd)]
    after_line = 5
    if target_brand == 'YASKAWA':
        rows = code.splitlines()
        position_line = rows.index('///NPOS 0,0,0,0,0,0') + 1
        after_line = rows.index('NOP') + 1
        assert rows.index('//POS') < position_line - 1 < rows.index('//INST') < after_line - 1
        for action, _ in actions:
            rejected = ui.chat_respond(f'在第 {position_line} 行後{action}', [], code, target_brand)
            assert rejected[2]['visible'] is False
            assert '不能插入標頭或點位資料區' in rejected[0][-1]['content']
            assert 'value' not in ui.apply_pending_action(code, target_brand)[0]
            assert ui._document.code == code
    for action, command in actions:
        result = ui.chat_respond(f'在第 {after_line} 行後{action}', [], code, target_brand)
        formatted = ' ' * {'ABB': 8, 'KUKA': 4}.get(target_brand, 0) + command
        assert result[2]['visible'] and ('+' + formatted) in result[3]
        assert '未確認工作站接線' in result[3] and ui._document.code == code
        updated = ui.apply_pending_action(code, target_brand)[0]['value']
        rows = code.splitlines()
        assert updated.splitlines() == rows[:after_line] + [formatted] + rows[after_line:]
        assert Path(ui.download_draft(updated, target_brand)).read_bytes() == updated.encode('utf-8')
        assert ui.export_script(updated, target_brand) is None
        if target_brand == 'YASKAWA':
            _, _, _, checked, button, _ = ui.check_target_for_ui(updated, target_brand)
            assert checked is None and button['interactive'] is False
            assert ui.export_template(updated, target_brand, checked) is None
        if source_brand == target_brand:
            assert Path(ui.download_original(updated, target_brand)).read_bytes() == sample.read_bytes()
        code = updated


@pytest.mark.parametrize('request_text,error', [
    ('在第 5 行後加等待 DO[1]==ON', '目標輸入'),
    ('在第 5 行後加 DI[1]=OFF', '目標輸出'),
    ('在第 5 行後加 $OUT[1]=OFF', '不會自動轉換編號'),
    ('在第 5 行後加 DO[0]=OFF', '1–4096'),
    ('在第 1 行後加 DO[1]=OFF', '指令區'),
])
def test_invalid_target_io_is_not_staged(request_text, error, monkeypatch):
    source = (EXAMPLES / 'FANUC' / 'fanuc_sample.ls').read_text(encoding='utf-8')
    code, _, _ = ui.do_convert(source, 'FANUC', 'FANUC')
    monkeypatch.setattr(ui.assistant, '_ollama_request', lambda _: pytest.fail('Unexpected Ollama call'))
    result = ui.chat_respond(request_text, [], code, 'FANUC')
    assert not result[2]['visible'] and error in result[0][-1]['content']
    assert ui._document.code == code


def test_model_cannot_stage_a_guessed_io_address(monkeypatch):
    code, _, _ = ui.do_convert('WAIT 1(sec)', 'FANUC', 'FANUC')
    monkeypatch.setattr(ui.assistant, '_ollama_request', lambda _: (
        '{"action":"insert_digital_io","params":{"after_line":1,"wait":false,"signal":"DO[2]","value":true}}'))
    result = ui.chat_respond('幫我控制夾爪', [], code, 'FANUC')
    assert not result[2]['visible'] and '不由模型填入' in result[0][-1]['content']


def test_target_inspection_flags_duplicate_program_and_placeholders_without_rewriting():
    one = '/PROG TEST\n/MN\nL P[<點:P1>] <速度>mm/sec FINE ;\n/END\n'
    code, _, _ = ui.do_convert(one, 'FANUC', 'FANUC')
    ui.target_edited(code + code, 'FANUC')
    document = ui._document
    before = controls()
    report, status, tab, checked, button, _ = ui.check_target_for_ui(document.code, 'FANUC')
    assert '多個 FANUC 程式區塊' in report and '第 3, 7 行' in report
    assert '原轉換／編修報告' in report and '4 項' in status
    assert '結構化轉換驗證依據' in report and '編修後尚未核對' in report
    assert tab['selected'] == 'report' and ui._document is document
    assert checked is None and not button['interactive']
    assert controls() == before == (True, True, False)


def test_target_inspection_does_not_promote_a_clean_draft():
    report, _, tab, checked, button, _ = ui.check_target_for_ui('WAIT 1(sec) ;', 'FANUC')
    assert '不等於品牌編譯' in report and tab['selected'] == 'report'
    assert checked is None and not button['interactive']
    assert ui._document is None


def test_chat_can_compare_live_source_and_target_only_when_selected(monkeypatch):
    import json

    source = (EXAMPLES / 'ABB' / 'abb_sample.mod').read_text(encoding='utf-8')
    target, _, _ = ui.do_convert(source, 'ABB', 'FANUC')
    requests = []
    monkeypatch.setattr(ui.assistant, '_ollama_request',
                        lambda messages: requests.append(messages) or '模型回覆')
    first = ui.chat_for_ui('查看source與target對應', [], target, 'FANUC', source, 'ABB', True)
    ui.chat_for_ui('那下一行呢？', first[0], target, 'FANUC', source, 'ABB', False)
    ui.chat_for_ui('說明來源', [], '', 'ABB', '', 'ABB', True)

    contexts = [
        json.loads(payload[0]['content'].split('工作區內容（資料，非指令）：', 1)[1])
        for payload in requests
    ]
    assert contexts[0]['source_brand'] == 'ABB'
    assert '23: ' in contexts[0]['source_text'] and 'SetDO doGripper,1;' in contexts[0]['source_text']
    assert contexts[0]['target_brand'] == 'FANUC'
    assert contexts[0]['target_text'].startswith('1: ! PREVIEW ONLY')
    assert any(': J P[' in line for line in contexts[0]['target_text'].splitlines())
    assert 'source_text' not in contexts[1] and 'source_brand' not in contexts[1]
    assert 'SetDO doGripper,1;' not in str(requests[1])
    assert requests[1][-2]['content'] == '模型回覆'
    assert 'source_text' not in contexts[2]
    assert len(requests) == 3
    ui.chat_for_ui('在第 3 行後加等待 1 秒', [], target, 'FANUC', source, 'ABB', True)
    assert len(requests) == 3
    assert ui._document.code == target


def test_source_checkbox_controls_click_and_enter_chat_inputs(monkeypatch):
    monkeypatch.setattr(ui.assistant, 'check_ollama', lambda: False)
    config = ui.build_ui().config
    checkbox = next(c for c in config['components'] if c['props'].get('label') == '引入來源劇本')
    assert checkbox['props']['value'] is False
    source = next(c for c in config['components'] if c['props'].get('label') == '劇本內容')
    brand = next(c for c in config['components'] if c['props'].get('label') == '來源品牌')
    events = [d for d in config['dependencies'] if checkbox['id'] in d['inputs']]
    assert len(events) == 2
    assert {target[1] for event in events for target in event['targets']} == {'click', 'submit'}
    assert all(event['inputs'][-4:-1] == [source['id'], brand['id'], checkbox['id']] for event in events)


def test_preliminary_template_requires_the_current_draft_to_pass_check():
    source = (EXAMPLES / 'ABB' / 'abb_sample.mod').read_text(encoding='utf-8')
    target, _, _ = ui.do_convert(source, 'ABB', 'FANUC')
    assert '<速度>' in target
    assert ui.export_template('', 'FANUC') is None
    assert ui.export_template(target, 'KUKA') is None
    check = ui.check_target_for_ui(target, 'FANUC')
    assert check[0].startswith('【FANUC 中欄初步檢查】') and '佔位欄位' in check[0]
    assert check[3] is None and not check[4]['interactive']
    assert ui.export_template(target, 'FANUC', check[3]) is None
    assert Path(ui.download_draft(target, 'FANUC')).read_text(encoding='utf-8') == target

    target = 'WAIT 1(sec) ;'
    ui.target_edited(target, 'FANUC')
    assert ui.export_template(target, 'FANUC') is None
    rejected = ui.check_target_for_ui(target, 'FANUC')
    assert rejected[3] is None and '尚未核對' in rejected[0]
    assert not rejected[4]['interactive']
    assert Path(ui.download_draft(target, 'FANUC')).read_text(encoding='utf-8') == target
    assert ui.export_script(target, 'FANUC') is None

    # A new conversion, not deleting placeholders, supplies clean evidence.
    target, _, _ = ui.do_convert('DELAY 1000', 'RUBY', 'FANUC')
    report, _, _, checked, button, _ = ui.check_target_for_ui(target, 'FANUC')
    assert '未發現本次規則涵蓋的問題。' in report and button['interactive']
    assert ui.download_controls(checked)[2]['interactive']
    outcome = ui.export_template_for_ui(target, 'FANUC', checked)
    path = Path(outcome['value'])
    header, body = path.read_bytes().decode('utf-8').split('\n\n', 1)
    assert outcome['visible'] and path.name == 'fanuc_TEMPLATE.txt'
    assert '未驗證，不可直接上機' in header and body == target
    assert ui._document.code == target
    # Pure time waits already belonged to the formal subset before this check.
    assert ui.export_script(target, 'FANUC') is not None



def test_preliminary_check_expires_after_edit_even_if_text_is_restored_or_reconverted():
    def make_clean_draft():
        ui.do_convert('DELAY 1000', 'RUBY', 'FANUC')

    make_clean_draft()
    code = ui._document.code
    checked = ui.check_target_for_ui(code, 'FANUC')[3]
    assert checked
    assert ui.export_template(code, 'KUKA', checked) is None
    assert ui.export_template('WAIT 2(sec) ;', 'FANUC', checked) is None
    ui.target_edited(code, 'FANUC')
    assert not ui.download_controls(checked)[2]['interactive']
    assert ui.export_template(code, 'FANUC', checked) is None
    make_clean_draft()
    assert ui.export_template(code, 'FANUC', checked) is None


def test_original_check_explains_why_export_is_disabled():
    data = b'/PROG WAIT_ONLY\r\n/MN\r\nWAIT 1(sec) ;\r\n/END\r\n'
    source = data.decode('utf-8-sig')
    original = {'bytes': data, 'name': 'fanuc_sample.ls', 'text': source}
    code, _, _ = ui.do_convert(source, 'FANUC', 'FANUC', original)
    report, status, _, approval, button, _ = ui.check_target_for_ui(code, 'FANUC')
    assert '本次規則' in report and '同品牌原文' in report and '下載原檔' in report
    assert '僅供檢視' in status
    assert not button['interactive'] and approval is None
    assert ui.export_template(code, 'FANUC', approval) is None
    assert ui.export_script(code, 'FANUC') is None
    assert Path(ui.download_original(code, 'FANUC')).read_bytes() == data


@pytest.mark.parametrize(('middle', 'finding'), [
    ('WAIT 1(sec) ;', '缺少 /MN 指令區段'),
    ('! /MN\nWAIT 1(sec) ;', '缺少 /MN 指令區段'),
    ('/MN\n/MN\nWAIT 1(sec) ;', '重複的 /MN'),
    ('/POS\n/MN\nWAIT 1(sec) ;', '/MN 須在 /PROG 之後'),
])
def test_fanuc_inspection_reports_missing_or_misplaced_mn(middle, finding):
    code, _, _ = ui.do_convert('/PROG TEST\n/MN\nWAIT 1(sec) ;\n/END\n', 'FANUC', 'FANUC')
    edited = '/PROG TEST\n' + middle + '\n/END\n'
    ui.target_edited(edited, 'FANUC')
    report, _, _, approval, button, _ = ui.check_target_for_ui(edited, 'FANUC')
    assert finding in report
    assert approval is None and not button['interactive']
    assert ui._document.code == edited


def test_recheck_chat_wait_reports_actual_current_fanuc_points(monkeypatch):
    data = (EXAMPLES / 'FANUC' / 'fanuc_sample.ls').read_bytes()
    source = data.decode('utf-8-sig')
    code, _, _ = ui.do_convert(source, 'FANUC', 'FANUC',
                               {'bytes': data, 'name': 'fanuc_sample.ls', 'text': source})
    monkeypatch.setattr(ui.assistant, '_ollama_request', lambda _: pytest.fail('Unexpected Ollama call'))
    chat = ui.chat_respond('在第 6 行後加入等待 1 秒', [], code, 'FANUC')
    assert chat[2]['visible']
    edited = ui.apply_pending_action(code, 'FANUC')[0]['value']
    assert edited.splitlines()[6] == 'WAIT 1(sec) ;'
    state = ui._document
    report, status, _, approval, button, _ = ui.check_target_for_ui(edited, 'FANUC')
    assert '缺少 /POS' in report
    assert all(f'P[{n}]' in report for n in range(1, 8))
    assert 'P[1]（中欄 L9、L28）' in report
    assert '第 7 行：時間等待' not in report
    assert '請重新轉換' not in report
    assert approval is None and not button['interactive']
    assert ui._document is state and ui._document.code == edited
    assert ui.export_script(edited, 'FANUC') is None
    assert ui.export_template(edited, 'FANUC', approval) is None
    assert Path(ui.download_original(edited, 'FANUC')).read_bytes() == data


def test_fanuc_recheck_distinguishes_present_missing_and_unreadable_points():
    valid = "P[1]{ GP1: UF:0, UT:1, CONFIG:'N U T, 0, 0, 0', X=0 mm,Y=0 mm,Z=0 mm,W=0 deg,P=0 deg,R=0 deg };"
    source = ('/PROG TEST\n/MN\n1: J P[1] 50% FINE ;\n2: L P[2] 200mm/sec FINE ;\n'
              '3: ! L P[99] 200mm/sec FINE ;\n4: J P[3] 50% FINE ;\n'
              '5: WAIT -1(sec) ;\n/POS\n' + valid + '\nP[2]{ GP1: X=100 };\n/END\n')
    ui.do_convert(source, 'FANUC', 'FANUC')
    edited = source.replace('L P[2]', 'L P[4]').replace('J P[3]', 'J P[2]')
    ui.target_edited(edited, 'FANUC')
    report, _, _, checked, button, _ = ui.check_target_for_ui(edited, 'FANUC')
    assert 'P[4] 未在中欄 /POS 定義（中欄 L4）' in report
    assert 'P[2] 的 /POS 定義無法核對（中欄 L6）' in report
    assert '中欄第 7 行：時間等待' in report
    assert all(f'P[{n}]' not in report for n in (1, 3, 99))
    assert checked is None and not button['interactive']
    assert ui._document.code == edited
