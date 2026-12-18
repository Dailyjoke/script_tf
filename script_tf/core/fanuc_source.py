"""Shared FANUC LS section, instruction and single-GP1 point parsing.

Source facts only; target calibration and rendering belong to each draft.
"""
from dataclasses import dataclass
import re


NUM = r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)'

REF = r'(P|PR)\[(\d+)\]'

@dataclass(frozen=True)
class NativePoint:
    kind: str
    values: tuple[float, ...]
    raw: str
    line: int = 0

def parse_positions(script):
    """Only unambiguous, complete, single GP1 points are in this release."""
    section = re.search(r'^/POS\s*$(.*?)(?=^/END\b|\Z)', script, re.M | re.S)
    points = {}
    if not section:
        return points
    mask = re.search(r'\bDEFAULT_GROUP\s*=\s*([^;\n]+)', script)
    if mask:
        groups = [part.strip() for part in mask[1].split(',')]
        if groups[0] != '1' or any(part != '*' for part in groups[1:]):
            return points
    for match in re.finditer(r'P\[(\d+)(?::[^\]]*)?\]\s*\{(.*?)\}\s*;', section[1], re.S):
        key, raw = match[1], match[2]
        line = script.count("\n", 0, section.start(1) + match.start(2)) + 1
        point = None
        groups = re.findall(r'GP(\d+)\s*:', raw)
        fields = re.findall(r'\b(J\d+|X|Y|Z|W|P|R)\s*=\s*(' + NUM + r')\s*(mm|deg)\b', raw)
        values = {k: float(v) for k, v, unit in fields}
        units = {k: unit for k, v, unit in fields}
        cart = set('XYZWPR')
        joint = {f'J{i}' for i in range(1, 7)}
        assignments = re.findall(r'\b(\w+)\s*=', raw)
        if groups == ['1'] and len(fields) == len(values) == len(assignments) == 6:
            if set(values) == cart and re.search(r"CONFIG\s*:\s*'[^']+'", raw) and all(units[k] == ('mm' if k in 'XYZ' else 'deg') for k in cart):
                point = NativePoint('cartesian', tuple(values[k] for k in 'XYZWPR'), raw, line)
            elif set(values) == joint and all(units[k] == 'deg' for k in joint):
                point = NativePoint('joint', tuple(values[f'J{i}'] for i in range(1, 7)), raw, line)
        # Duplicate definitions cannot select an arbitrary value.
        points[key] = None if key in points else point
    return points

def source_rows(script):
    rows, attrs = [], []
    section = 'mn' if not re.search(r'^/MN\s*$', script, re.M) else ''
    for line, raw in enumerate(script.splitlines(), 1):
        text = raw.strip()
        if text.startswith('/'):
            section = {'/MN': 'mn', '/ATTR': 'attr'}.get(text, '')
            continue
        if section == 'attr':
            attrs.append((line, raw))
        elif section == 'mn' and text:
            text = re.sub(r'^\d+\s*:\s*', '', text).strip()
            rows.append((line, raw, text.rstrip(';').strip()))
    return rows, attrs

def classify_instruction(text):
    patterns = [
        ('label', r'LBL\[(\d+)\]'),
        ('jump', r'JMP LBL\[(\d+)\]'),
        ('if_jump', r'IF\s*\((.+)\)\s*,\s*JMP LBL\[(\d+)\]'),
        ('assign', r'PR\[(\d+)\]\s*=\s*' + REF),
        ('component', r'PR\[(\d+),(\d+)\]\s*=\s*(.+)'),
        ('move', r'(J|L)\s+' + REF + r'\s+(' + NUM + r')(mm/sec|%)\s+(FINE|CNT\d+)(?:\s+(Offset|Tool_Offset),PR\[(\d+)\])?'),
        ('register', r'R\[(\d+)\]\s*=\s*(.+)'),
        ('wait', r'WAIT\s+(' + NUM + r')\(sec\)'),
        ('io', r'(DO|WAIT DI)\[(\d+)\]\s*=\s*(ON|OFF)'),
        ('context', r'(UTOOL_NUM|UFRAME_NUM)\s*=\s*(\d+)'),
        ('end', r'END'),
    ]
    if text.startswith('!'):
        return 'comment', (text[1:].strip(),)
    for kind, pattern in patterns:
        if match := re.fullmatch(pattern, text):
            return kind, match.groups()
    return 'unsupported', ()


def revision_suggestions(script):
    """Advisory single-GP1 LS consistency findings with physical source lines."""
    def line_at(offset):
        return script.count('\n', 0, offset) + 1

    def section(name):
        return re.search(
            rf'(?ms)^[ \t]*/{name}[ \t]*\r?$\n(.*?)(?=^[ \t]*/[A-Z]|\Z)', script
        )

    suggestions = []
    attr, mn, pos = (section(name) for name in ('ATTR', 'MN', 'POS'))
    uses = {}
    if mn:
        rows = mn[1].splitlines()
        count = sum(bool(re.match(r'^[ \t]*\d+[ \t]*:', row)) for row in rows)
        line_count = re.search(r'(?mi)^[ \t]*LINE_COUNT[ \t]*=[ \t]*(\d+)[ \t]*;', attr[1]) if attr else None
        if line_count and int(line_count[1]) != count:
            line = line_at(attr.start(1) + line_count.start())
            suggestions.append(
                f'L{line}：LINE_COUNT = {line_count[1]}，但 /MN 有 {count} 筆編號行（含編號註解）。'
                f' 建議依原廠匯出格式核對是否應改為 {count}；不自動重算。'
            )
        active_tool = None
        for line, row in enumerate(rows, line_at(mn.start(1))):
            command = re.sub(r'^[ \t]*\d+[ \t]*:[ \t]*', '', row).strip().split(';', 1)[0].strip()
            if re.match(r'^UTOOL_NUM\s*=', command, re.I):
                literal = re.fullmatch(r'UTOOL_NUM\s*=\s*(\d+)', command, re.I)
                active_tool = (int(literal[1]), line) if literal else None
            elif re.match(r'^(?:IF|ELSE|ENDIF|JMP|LBL|CALL|RUN|SELECT|FOR|ENDFOR|END)\b', command, re.I):
                active_tool = None
            elif active_tool:
                motion = re.match(r'^[JL]\s+P\[(\d+)(?::[^\]]*)?\]', command, re.I)
                if motion:
                    uses.setdefault(motion[1], []).append((line, *active_tool))
    if not pos:
        return suggestions
    for match in re.finditer(r'(?m)^[ \t]*P\[(\d+)(?::[^\]]*)?\]\s*\{([^}]+)\}', pos[1]):
        point_id, raw = match.groups()
        if re.findall(r'\bGP(\d+)\s*:', raw) != ['1']:
            continue
        base = pos.start(1) + match.start(2)
        config = re.search(r'(?m)^[ \t]*CONFIG[ \t]*:', raw)
        joint_fields = set(re.findall(r'\b(J[1-6])\s*=\s*' + NUM + r'\s*deg\b', raw))
        if config and joint_fields == {f'J{i}' for i in range(1, 7)} and not re.search(r'\b[XYZWPR]\s*=', raw):
            suggestions.append(
                f'L{line_at(base + config.start())}：P[{point_id}] 是 J1～J6 關節點，仍有 CONFIG。'
                ' 若要還原純關節點格式，建議移除該欄位，保留六軸角度。'
            )
        ut = re.search(r'\bUT[ \t]*:[ \t]*(\d+)\b', raw)
        if not ut:
            continue
        mismatches = [(move, tool, selection) for move, tool, selection in uses.get(point_id, ())
                      if tool != int(ut[1])]
        if mismatches:
            move, tool, selection = mismatches[0]
            suggestions.append(
                f'L{line_at(base + ut.start())}：P[{point_id}] 的 UT : {ut[1]} 與 /MN L{move} '
                f'之前的 UTOOL_NUM={tool}（L{selection}）不同。'
                ' 建議核對原始教點與工具設定；若原教點使用該工具，再還原其 UT。'
            )
    return suggestions
