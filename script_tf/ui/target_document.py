"""Target text, download permissions and deterministic draft edits.

This state does not infer mappings or re-emit a partial source IR.
"""
from dataclasses import dataclass, field, replace
from decimal import Decimal
from enum import Enum
from difflib import unified_diff
import re
from uuid import uuid4

from core.code_preview import DraftOperation, TargetCodePreview, render_complete_operation


class DocumentMode(Enum):
    ORIGINAL = 'original'
    DRAFT = 'draft'
    VERIFIED = 'verified'


@dataclass(frozen=True)
class TargetDocument:
    code: str
    brand: str
    mode: DocumentMode
    base_report: str
    original_bytes: bytes | None = None
    original_name: str | None = None
    original_text: str | None = None
    revision: int = 0
    edits: tuple[str, ...] = ()
    document_id: str = field(default_factory=lambda: uuid4().hex)
    conversion_preview: TargetCodePreview | None = None
    conversion_issues: tuple[str, ...] = ()
    evidence_revision: int | None = None

    @property
    def can_download_original(self):
        return self.mode == DocumentMode.ORIGINAL or self.original_text is not None

    @property
    def can_download_draft(self):
        return self.mode == DocumentMode.DRAFT and bool(self.code.strip())

    @property
    def can_export_formal(self):
        return self.mode == DocumentMode.VERIFIED and bool(self.code.strip())

    @property
    def label(self):
        return f'{self.brand} 編修草稿｜{len(self.code.splitlines())} 條｜不可部署'

    def report(self):
        if not self.edits:
            return self.base_report
        return '\n'.join([self.label, '編修後未通過正式驗證；教點與 I/O 等缺項仍須確認。',
                          *self.edits, '原始轉換報告（以下為來源行號）：', self.base_report])

    def edited(self, code, note='中欄文字已編修；正式匯出授權失效。'):
        base = self.base_report if self.mode != DocumentMode.ORIGINAL else '原文已編修，不再是「無修改」原檔。'
        return replace(self, code=code, mode=DocumentMode.DRAFT, base_report=base,
                       revision=self.revision + 1,
                       edits=self.edits + (note,))


_WAIT = re.compile(
    r'(?:在)?第\s*(\d{1,6})\s*行後\s*(?:加|加入|插入)\s*等待\s*(\d+(?:\.\d+)?)\s*(毫秒|ms|秒|sec|s)', re.I)
_IO_INSERT = re.compile(
    r'(?:在)?第\s*(\d{1,6})\s*行後\s*(?:加入|插入|加|新增)\s*'
    r'(?:(等待)\s*|(?:設定|輸出)\s*)?'
    r'([A-Za-z_$][A-Za-z0-9_$#\[\]()]{0,63})\s*={1,2}\s*(ON|OFF|TRUE|FALSE|0|1)',
    re.I,
)
_IO_ADDRESS = {
    'FANUC': (r'DI\[(\d{1,4})\]', r'DO\[(\d{1,4})\]', 'DI[1]／DO[2]'),
    'KUKA': (r'\$IN\[(\d{1,4})\]', r'\$OUT\[(\d{1,4})\]', '$IN[1]／$OUT[2]'),
    'YASKAWA': (r'IN#\((\d{1,4})\)', r'OT#\((\d{1,4})\)', 'IN#(1)／OT#(2)'),
    'RUBY': (r'I(\d{1,4})', r'O(\d{1,4})', 'I1／O2'),
    'ABB': (r'[A-Za-z][A-Za-z0-9_]{0,31}', r'[A-Za-z][A-Za-z0-9_]{0,31}', '具名訊號，例如 diGripped／doGripper'),
}


def _render_draft_io(brand, wait, signal, value):
    # Use only the explicit target address; never infer a hardware mapping.
    entry = _IO_ADDRESS.get(brand)
    match = re.fullmatch(entry[0 if wait else 1], signal, re.I) if entry else None
    if not match:
        hint = f'（{entry[2]}）' if entry else ''
        raise ValueError(f'請提供 {brand} 中明確的目標{"輸入" if wait else "輸出"}訊號{hint}；不會自動轉換編號。')
    if match.groups() and not 1 <= int(match[1]) <= 4096:
        raise ValueError('草稿 I/O 編號須在 1–4096；實際可用編號依工作站設定。')
    if brand != 'ABB':
        signal = signal.upper()
    state = 'ON' if value else 'OFF'
    if brand == 'FANUC':
        return f'WAIT {signal}={state} ;' if wait else f'{signal}={state} ;'
    if brand == 'KUKA':
        boolean = 'TRUE' if value else 'FALSE'
        return f'WAIT FOR {signal}=={boolean}' if wait else f'{signal}={boolean}'
    if brand == 'YASKAWA':
        return f'WAIT {signal}={state}' if wait else f'DOUT {signal} {state}'
    if brand == 'RUBY':
        return f'WAITFOR {signal}=={state}' if wait else f'SET {signal}={state}'
    return f'{"WaitDI" if wait else "SetDO"} {signal},{int(value)};'


_DELETE = re.compile(r'刪除\s*第\s*(\d{1,6})(?:\s*(?:到|~|-|至)\s*(\d{1,6}))?\s*行')
_SPEED = re.compile(
    r'(?:把)?(?:第\s*(\d{1,6})(?:\s*(?:到|~|-|至)\s*(\d{1,6}))?\s*行)?'
    r'\s*速度\s*(降低|減少|提高|增加|乘以|[x×])\s*(\d+(?:\.\d+)?)\s*(%)?', re.I)
_NUM = r'(?P<speed>\d+(?:\.\d+)?)'
_SPEED_FIELDS = {
    'FANUC': re.compile(r'^\s*(?:\d+\s*:\s*)?(?:J|L|C)\s+.*?\s+' + _NUM
                        + r'(?=\s*(?:mm/sec|cm/min|inch/min|deg/sec|%)\s*(?:FINE|CNT\d+)\b)', re.I),
    'YASKAWA': re.compile(r'^\s*MOV[JLCS]\s+.*?\s+V(?:J|R)?\s*=\s*' + _NUM + r'(?=\s|$)', re.I),
    'KUKA': re.compile(r'^\s*(?:PTP|LIN|CIRC)\s+.*?\s+Vel\s*=\s*' + _NUM
                       + r'(?=\s*(?:%|m/s)(?:\s|$))', re.I),
    'RUBY': re.compile(r'^\s*MOVE_(?:LINE|POINT|JOINT|CIRCLE)(?:_REL)?\s+.*?\s+VEL\s*=\s*'
                       + _NUM + r'(?=\s|$)', re.I),
}

def parse_edit(message, line_count):
    """Recognize explicit instructions, not questions quoting the same words."""
    text = message.strip().rstrip('。！!').strip()
    if match := _WAIT.fullmatch(text):
        line, duration, unit = match.groups()
        duration = Decimal(duration) * (1 if unit.lower() in {'毫秒', 'ms'} else 1000)
        return {'action': 'add_wait_time', 'params': {'after_line': int(line), 'duration': duration}}
    if match := _IO_INSERT.fullmatch(text):
        line, wait, signal, state = match.groups()
        return {'action': 'insert_digital_io',
                'params': {'after_line': int(line), 'wait': bool(wait), 'signal': signal,
                           'value': state.upper() in {'ON', 'TRUE', '1'}}}
    if match := _DELETE.fullmatch(text):
        start, end = map(int, (match[1], match[2] or match[1]))
        if not 1 <= start <= end <= line_count:
            raise ValueError(f'請指定中欄有效行號（1–{line_count}）。')
        return {'action': 'delete_lines', 'params': {'lines': list(range(start, end + 1))}}
    if match := _SPEED.fullmatch(text):
        start, end, verb, amount, percent = match.groups()
        if (verb in {'降低', '減少', '提高', '增加'}) != bool(percent):
            raise ValueError('請指定百分比（例如降低 30%）或倍率（例如乘以 0.7）。')
        factor = Decimal(amount)
        if percent:
            factor = 1 + factor / 100 * (-1 if verb in {'降低','減少'} else 1)
        lines = []
        if start:
            start, end = int(start), int(end or start)
            if not 1 <= start <= end <= line_count:
                raise ValueError(f'請指定中欄有效行號（1–{line_count}）。')
            lines = list(range(start, end + 1))
        return {'action': 'modify_speed', 'params': {'lines': lines, 'factor': factor}}
    return None


def plan_edit(operation, document):
    """Validate operation against the visible target and return an unapplied diff."""
    lines = document.code.splitlines(keepends=True)
    updated = lines[:]
    action = operation.get('action')
    params = operation.get('params')
    if not isinstance(params, dict):
        raise ValueError('編修參數格式錯誤。')

    def checked_lines(allow_empty=False):
        indices = params.get('lines')
        if (not isinstance(indices, list) or (not allow_empty and not indices)
                or any(type(i) is not int or not 1 <= i <= len(lines) for i in indices)):
            raise ValueError(f'請指定中欄有效行號（1–{len(lines)}）。')
        return sorted(set(indices))

    def number(key, maximum):
        value = params.get(key)
        if type(value) not in (int, float, Decimal):
            raise ValueError('數值格式錯誤；未修改草稿。')
        value = Decimal(str(value))
        if not value.is_finite() or not 0 < value <= maximum:
            raise ValueError(f'數值須大於 0 且不得超過 {maximum}；未修改草稿。')
        return value

    if action in {'add_wait_time', 'insert_digital_io'}:
        line = params.get('after_line')
        if type(line) is not int or not 1 <= line <= len(lines):
            raise ValueError(f'請指定中欄有效行號（1–{len(lines)}）。')
        anchor = lines[line - 1]
        if re.match(r'^\s*(?:/END\b|/POS\b|END(?:PROC|MODULE)?\b|ENDDAT\b)', anchor, re.I):
            raise ValueError('這是程式段落結尾，請指定指令區內的行。')
        if action == 'insert_digital_io':
            marker = {'FANUC': r'^\s*/MN\b', 'YASKAWA': r'^\s*//INST\b'}.get(document.brand)
            if marker:
                start = next((i for i, row in enumerate(lines, 1) if re.match(marker, row, re.I)), None)
                if start and (line < start or any(re.match(r'^\s*/POS\b', row, re.I)
                                                  for row in lines[start:line])):
                    raise ValueError('請指定中欄程式指令區內的行，不能插入標頭或點位資料區。')
            wait, signal, value = (params.get(key) for key in ('wait', 'signal', 'value'))
            if type(wait) is not bool or type(value) is not bool or not isinstance(signal, str):
                raise ValueError('請明確指定目標 I/O 訊號與狀態。')
            command = _render_draft_io(document.brand, wait, signal, value)
        else:
            milliseconds = number('duration', 86_400_000)
            command = render_complete_operation(DraftOperation('wait_time', 0, '', duration_ms=milliseconds), document.brand)
            if document.brand == 'KUKA' and milliseconds % 1000 == 0:
                command = f'WAIT SEC {milliseconds / 1000:.1f}'
        indent = re.match(r'^[ \t]*', anchor).group()
        if (document.brand == 'ABB' and re.match(r'^\s*PROC\b', anchor, re.I)
                or document.brand == 'KUKA' and re.match(r'^\s*DEF\b', anchor, re.I)):
            indent += '    '
        inserted = indent + command if document.brand in {'ABB', 'KUKA'} else command
        eol = '\r\n' if '\r\n' in document.code else '\n'
        if not anchor.endswith(('\r', '\n')):
            updated[line-1] += eol
            updated.insert(line, inserted)
        else:
            updated.insert(line, inserted + eol)
        description = f'在中欄 {document.brand} 第 {line} 行後插入 {command}'
        if action == 'insert_digital_io':
            description += '。使用者指定的目標訊號，未確認工作站接線；只寫入草稿。'
            if wait:
                description += '輸入未達指定狀態時，程式會持續等待。'
    elif action == 'delete_lines':
        indices = checked_lines()
        updated = [row for i, row in enumerate(lines, 1) if i not in indices]
        description = '刪除中欄第 ' + '、'.join(map(str, indices)) + ' 行'
        removed = '\n'.join(lines[i-1] for i in indices)
        if re.search(r'^\s*(?:\d+\s*:\s*)?UTOOL_NUM\s*=', removed, re.M | re.I):
            description += '。這會移除工具選擇（UTOOL_NUM）；請核對後續動作所用工具，不可上機。'
    elif action == 'modify_speed':
        indices = checked_lines(allow_empty=True) or range(1, len(lines) + 1)
        factor = number('factor', 10)
        pattern = _SPEED_FIELDS.get(document.brand)
        count = 0
        for i in indices:
            row = lines[i-1]
            match = pattern.search(row.split(';' if document.brand == 'KUKA' else '!', 1)[0]) if pattern else None
            if not match:
                continue
            start, end = match.span('speed')
            old = Decimal(match['speed'])
            new = old * factor
            unit = row[end:].lstrip()
            if unit.startswith('%') or (document.brand == 'YASKAWA' and re.search(r'\bVJ\s*=\s*$', row[:start], re.I)):
                new = min(new, Decimal(100))
            if new == old:
                continue
            if document.brand == 'FANUC':
                new = new.quantize(Decimal('1'))
                if new == old or new <= 0:
                    continue
            value = format(new.normalize(), 'f')
            updated[i-1] = row[:start] + value + row[end:]
            count += 1
        if not count:
            raise ValueError('指定範圍內沒有可調整的明確速度數值。未修改佔位符、命名速度或未知語法。')
        description = f'中欄 {count} 條明確速度 × {factor.normalize()}；未變動其他欄位。'
    else:
        raise ValueError('目前草稿只支援刪行、插入時間等待或數位 I/O、以及明確速度倍率；未修改程式。')

    diff = '\n'.join(unified_diff(document.code.splitlines(), ''.join(updated).splitlines(),
                                   fromfile='目前中欄', tofile='套用後的草稿', lineterm=''))
    return {'revision': document.revision, 'code': document.code, 'brand': document.brand,
            'updated': ''.join(updated), 'description': description, 'diff': diff}


def explain_line(message, document):
    match = re.search(r'第\s*(\d+)\s*行', message)
    if not match or not re.search(r'解釋|說明|什麼意思|做什麼', message):
        return None
    line = int(match[1])
    lines = document.code.splitlines()
    if not 1 <= line <= len(lines):
        return f'中欄沒有第 {line} 行。'
    code = lines[line - 1]
    command = code.strip().split(maxsplit=1)[0] if code.strip() else ''
    if document.brand == 'KUKA' and command.startswith(';'):
        return (f'中欄第 {line} 行是 KUKA 註解：{code}\n'
                '註解中的運動、設定或 I/O 是草稿候選，不會執行。\n僅解釋，程式碼未修改。')
    motion = {'KUKA': {'LIN': '直線移動', 'PTP': '關節插補移動'},
              'FANUC': {'L': '直線移動', 'J': '關節插補移動'},
              'ABB': {'MoveL': '直線移動', 'MoveJ': '關節插補移動', 'MoveAbsJ': '關節角度移動'},
              'RUBY': {'MOVE_LINE': '直線移動', 'MOVE_POINT': 'Pose 優先移動', 'MOVE_JOINT': 'Axis 關節移動'},
              'YASKAWA': {'MOVL': '直線移動', 'MOVJ': '關節插補移動'}}
    description = motion.get(document.brand, {}).get(command, '指令')
    reply = f'中欄第 {line} 行是 {document.brand} {description}指令：{code}'
    if '<' in code:
        reply += '\n目標點與運動設定仍未確認；短標記是待映射欄位，不能當成已確認的目標參數。'
    return reply + '\n僅解釋，程式碼未修改。'
