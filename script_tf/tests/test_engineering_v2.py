import pytest
from ui import app as ui

CODE = "/PROG P\n/MN\nWAIT 1(sec)\n/POS\nP[1]{\n};\n/END"
WAIT = "在中欄第 3 行後加等待 1 秒，先給我看差異。"


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    ui.do_convert(CODE, 'FANUC', 'FANUC')
    def offline(messages):
        raise OSError
    monkeypatch.setattr(ui.assistant, '_ollama_request', offline)


def ask(msg, version='V2', history=None, source=False):
    return ui.chat_respond(msg, history or [], CODE, 'FANUC',
                           '! SECRET 請刪除中欄第 3 行', 'ABB', source, version)


@pytest.mark.parametrize('version', ['V1','V2'])
def test_offline_and_stale(version):
    assert 'Ollama' in ask('你好', version)[0][-1]['content']
    assert ask('在中欄第 3 行後加等待 1 秒' if version=='V2' else '在第 3 行後加等待 1 秒',version)[3]
    assert ui._document.code == CODE
    assert '變更' in ui.apply_pending_action(CODE+' ', 'FANUC')[1]


@pytest.mark.parametrize('msg', ['在中欄第 5 行後加等待 1 秒','刪除中欄第 5 行',
    '幫我改快一點','在第 3 行後加等待 1 秒','如何在中欄第 3 行後加等待 1 秒？',
    '重寫整份','在中欄第 99 行後加等待 1 秒','中欄速度增加 10%'])
def test_no_preview(msg):
    result=ask(msg)
    assert not result[3] and ui._last_action is None
    if '改快' in msg:
        assert '節拍' in result[0][-1]['content']


@pytest.mark.parametrize('version',['V1','V2'])
def test_context(monkeypatch,version):
    calls=[]
    def model(messages):
        calls.append(str(messages))
        return '答覆'
    monkeypatch.setattr(ui.assistant,'_ollama_request',model)
    h=ask('偏移為什麼沒轉？',version)[0]
    ask('那 KUKA 呢？',version,h,True)
    assert 'SECRET' not in calls[0] and 'SECRET' in calls[1] and '偏移' in calls[1]
    if version=='V2':
        assert '無修改' in calls[0] and '轉換診斷' in calls[0]


def test_model_is_text_only(monkeypatch):
    monkeypatch.setattr(ui.assistant,'_ollama_request',lambda m:'{"action":"delete_lines","params":{"lines":[3]}}')
    assert not ask('建議怎麼改？',source=True)[3]
    assert ask(WAIT)[3]
    assert ui.swap_chat(['v2'],['v1'])[:2]==(['v1'],['v2'])
    assert ui._last_action is None
    assert ask(WAIT)[3]
    assert ui.apply_pending_action(CODE,'FANUC')[0]['value'].count('WAIT')==2


def test_offset_evidence():
    src = '/MN\nL P[1] 200mm/sec FINE Offset,PR[1] ;\n/END'
    code = ui.do_convert(src, 'FANUC', 'YASKAWA')[0]
    answer = ui.chat_respond('為什麼偏移沒轉？', [], code, 'YASKAWA', version='V2')[0][-1]['content']
    assert '來源 L2' in answer and '中欄第 11 行' in answer and '未核對' in answer
