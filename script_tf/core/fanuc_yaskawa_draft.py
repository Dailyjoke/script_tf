"""FANUC LS → Yaskawa INFORM v1.1 review text; never commissioned output."""
from decimal import Decimal
from fractions import Fraction
import re

from core.code_preview import DraftOperation, InstructionPreview, TargetCodePreview, number
from core.fanuc_pr_analysis import analyze_pr, pr_type
from core.fanuc_source import NUM, classify_instruction, parse_positions, source_rows
from core.ir import UnsupportedOffsetAction
from core.preview import MissingMapping
from core.io_draft import resolve_io
from core.yaskawa_speed import target_note, target_v, validate_v_unit


_PR_DIAGNOSTICS = {
    'TODO_UNREACHABLE': '來源的可達路徑不會到此行',
    'TODO_MISSING_PR': '未證明整筆位置已初始化，不猜測第 3 分量',
    'TODO_PR_PARTIAL_INIT': '部分可達路徑未先整筆初始化',
    'TODO_PR_TYPE_CONFLICT': '可達路徑混用 Cartesian 與 Joint',
    'TODO_PULSE_CONVERSION': '來源 Joint 是角度；不可直接填入目標脈波或脈波增量',
    'TODO_PR_COMPONENT_SEMANTICS': '僅支援 Cartesian Z 的常數賦值或同分量加減常數；不能精確換算時保留原文',
    'TODO_PR_REGISTER_MAPPING': '位置變數或基準點的目標變數配置待確認',
    'TODO_MISSING_POS': '找不到完整且唯一的來源基準點',
}


def _motion_speed_valid(motion, speed, unit):
    return (Decimal(speed) > 0
            and (unit == '%' and Decimal(speed) <= 100 if motion == 'J' else unit == 'mm/sec'))


def _classify_row(text):
    if text.startswith('!'):
        return '', classify_instruction(text)
    instruction = text.split('!', 1)[0].rstrip().rstrip(';').strip()
    normalized = instruction.upper().replace('MM/SEC', 'mm/sec').replace('(SEC)', '(sec)')
    # Preserve the raw row for the report, but canonicalize PR indices for dataflow.
    normalized = re.sub(r'\bPR\s*\[\s*0*(\d+)\s*(?:,\s*0*(\d+)\s*)?\]',
                        lambda m: 'PR[' + m[1] + (',' + m[2] if m[2] is not None else '') + ']',
                        normalized)
    return instruction, classify_instruction(normalized)


def _pr_commands(parsed_kind, parts, state, points, work, bases, target_v_unit):
    """Return review-only instruction spellings, never target register contents."""
    if state is None:
        return (), 'TODO_UNREACHABLE'
    if parsed_kind == 'assign':
        key, source_kind, source = parts
        if source_kind == 'P':
            point = points.get(source)
            if not point:
                return (), 'TODO_MISSING_POS'
            typ = point.kind
            origin = bases.get(source)
        else:
            typ, errors = pr_type(state.get(source))
            if errors:
                return (), errors[0]
            origin = work.get(source)
    else:
        key = parts[0] if parsed_kind == 'component' else parts[2]
        typ, errors = pr_type(state.get(key))
        if errors:
            return (), errors[0]
        origin = None
    if typ == 'joint':
        return (), 'TODO_PULSE_CONVERSION'
    register = work.get(key)
    if not register or (parsed_kind == 'assign' and not origin):
        return (), 'TODO_PR_REGISTER_MAPPING'
    if parsed_kind == 'assign':
        return (f'SET {register} {origin}',), None
    if parsed_kind == 'move':
        motion, _, _, speed, _, blend, _, _ = parts
        velocity = 'VJ=<待確認>' if motion == 'J' else f'V={target_v(speed, target_v_unit)}'
        termination = 'PL=<待確認>'
        return (f'{"MOVJ" if motion == "J" else "MOVL"} {register} {velocity} {termination}',), None
    _, component, rhs = parts
    if component != '3':
        return (), 'TODO_PR_COMPONENT_SEMANTICS'
    pattern = r'PR\[' + re.escape(key) + r',3\]\s*([+-])\s*(' + NUM + r')'
    operation = re.fullmatch(pattern, rhs)
    value = operation[2] if operation else rhs if re.fullmatch(NUM, rhs) else None
    if value is None:
        return (), 'TODO_PR_COMPONENT_SEMANTICS'
    scaled = Fraction(value) * 1000
    if operation and operation[1] == '-':
        scaled = -scaled
    if scaled.denominator != 1 or not -(2**31) <= scaled < 2**31:
        return (), 'TODO_PR_COMPONENT_SEMANTICS'
    if not operation:
        return (f'SETE {register} (3) {scaled.numerator}',), None
    return (f'GETE D001 {register} (3)', f'ADD D001 {scaled.numerator}', f'SETE {register} (3) D001'), None


def build_fanuc_yaskawa_draft(program, *, target_v_unit=None, io_map=None, circles=None):
    validate_v_unit(target_v_unit)
    script = program.metadata['fanuc_source']
    rows, attrs = source_rows(script)
    points = parse_positions(script)
    offsets = {a.source_line: a for a in program.actions if isinstance(a, UnsupportedOffsetAction)}
    names = re.findall(r'(?m)^/PROG[ \t]+(\S+)', script)
    name = names[0] if len(names) == 1 and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', names[0]) else 'FANUC_DRAFT'
    is_multi = len(re.findall(r'(?m)^/PROG\b', script)) > 1 or len(re.findall(r'(?m)^/MN[ \t]*\r?$', script)) > 1
    grouped, ops, instructions, body, refs = {}, [], [], [], {}
    classified = [_classify_row(text) for _, _, text in rows]
    parsed = [item[1] for item in classified]
    pr_keys = {m[1] for instruction, _ in classified for m in re.finditer(r'\bPR\s*\[\s*0*(\d+)', instruction, re.I)}
    work, bases, base_used = {}, {}, set()
    incoming = [None] * len(rows)
    if pr_keys and not is_multi:
        labels = {}
        for index, (kind, parts) in enumerate(parsed):
            if kind == 'label':
                labels.setdefault(parts[0], []).append(index)
        # The shared engine scans row text to discover referenced registers.
        analysis_rows = [(line, raw, re.sub(r'\bPR\s*\[\s*0*(\d+)', r'PR[\1', instruction.upper()))
                         for (line, raw, _), (instruction, _) in zip(rows, classified)]
        incoming = analyze_pr(analysis_rows, parsed, points, labels)
        base_keys = {p[2] for kind, p in parsed if kind == 'assign' and p[1] == 'P'
                     and points.get(p[2]) and points[p[2]].kind == 'cartesian'}
        if len(pr_keys) + len(base_keys) <= 999:
            work = {key: f'P{i:03d}' for i, key in enumerate(sorted(pr_keys, key=int), 1)}
            bases = {key: f'P{i:03d}' for i, key in enumerate(sorted(base_keys, key=int), len(work) + 1)}

    def require(field, detail, line):
        reason = f'{field} {detail}'
        grouped.setdefault((field, reason), set()).add(line)
        return reason

    for index, (line, raw, text) in enumerate(rows):
        if circles and line in circles:
            if item := circles[line]:
                instructions.append(item)
                ops.append(item.operation)
                body.extend(item.code.splitlines())
                for reason in item.missing:
                    require("TODO_ARC", reason, line)
            continue
        if text.startswith('!'):
            body.append("' " + text[1:].strip())
            continue
        instruction, (kind, parts) = classified[index]
        reasons = []
        op_kind, target, candidate = 'unsupported', '未支援指令', None
        point = signal = state = duration = None

        def gap(field, detail):
            reasons.append(require(field, detail, line))

        if line in offsets or re.search(r'\b(?:TOOL_OFFSET|OFFSET)\b', instruction, re.I):
            op_kind = 'unsupported_offset'
            gap('TODO_YASKAWA_OFFSET', 'v1.2 未實作；保留完整偏移原文，不產生普通運動')
        elif is_multi:
            gap('TODO_PROGRAM_SCOPE', 'v1.0 僅處理單一來源程式')
        elif kind in {'assign', 'component'} or (kind == 'move' and parts[1] == 'PR'):
            if kind == 'move':
                motion, _, key, speed, unit, blend, _, _ = parts
                point = f'PR[{key}]'
                target = 'MOVJ' if motion == 'J' else 'MOVL'
            elif kind == 'assign':
                point, target = f'PR[{parts[0]}]', 'SET'
            else:
                point, target = f'PR[{parts[0]}]', 'GETE/SETE'
            if kind == 'move' and not _motion_speed_valid(motion, speed, unit):
                gap('TODO_UNSUPPORTED_SYNTAX', '來源速度單位或數值無法作基礎草稿')
            else:
                commands, error = _pr_commands(kind, parts, incoming[index], points, work, bases, target_v_unit)
                if error:
                    gap(error, f'{point}：{_PR_DIAGNOSTICS[error]}')
                else:
                    gap('TODO_PR_REGISTER_MAPPING', 'P 與 D001 僅是草稿候選；未建立控制器變數')
                    gap('TODO_RCONF', 'Cartesian 組態及基準點內容未經目標控制器確認')
                    gap('TODO_CALIBRATION_DATA', '需核對目標工作站工具與座標系')
                    if kind == 'assign' and parts[1] == 'P':
                        base_used.add(parts[2])
                    if kind == 'move':
                        op_kind = 'joint' if motion == 'J' else 'linear'
                        if motion == 'J':
                            gap('TODO_SPEED_VJ', f'來源 {speed}%；不推定跨機型速度百分比等價')
                        else:
                            gap('TODO_SPEED_UNIT', f'來源 {speed} mm/s；{target_note(target_v_unit)}')
                        gap('TODO_APPROXIMATION', f'來源 {blend}；PL 待映射，不換算為固定 PL')
                    candidate = '\n'.join("' " + cmd for cmd in commands)
        elif kind == 'move':
            motion, ref, key, speed, unit, blend, _, _ = parts
            point = f'{ref}[{key}]'
            target = 'MOVJ' if motion == 'J' else 'MOVL'
            if not _motion_speed_valid(motion, speed, unit):
                gap('TODO_UNSUPPORTED_SYNTAX', '來源速度單位或數值無法作基礎草稿')
            else:
                op_kind = 'joint' if motion == 'J' else 'linear'
                if key not in refs:
                    refs[key] = f'C{len(refs):05d}'
                native = points.get(key)
                if native is None:
                    gap('TODO_MISSING_POS', f'{point} 缺完整唯一的 GP1 來源點，目標編號僅供文字追蹤')
                elif native.kind == 'joint':
                    gap('TODO_PULSE_CONVERSION', f'{point} 為 Joint，角度不是 Yaskawa 編碼器脈波')
                else:
                    gap('TODO_RCONF', f'{point} 為 Cartesian，來源 CONFIG 不能直接寫入 RCONF')
                gap('TODO_TARGET_POS', f'{point} → {refs[key]} 僅為草稿引用，未建立目標教點')
                gap('TODO_CALIBRATION_DATA', '需核對工具／基座／使用者座標與目標組態')
                if motion == 'L':
                    velocity = f'V={target_v(speed, target_v_unit)}'
                    gap('TODO_SPEED_UNIT', f'來源 {speed} mm/s；{target_note(target_v_unit)}')
                else:
                    velocity = 'VJ=<待確認>'
                    gap('TODO_SPEED_VJ', f'來源 {speed}%；不推定跨機型速度百分比等價')
                termination = 'PL=<待確認>'
                gap('TODO_APPROXIMATION', f'來源 {blend}；PL 待映射，不換算為固定 PL')
                candidate = f"' {target} {refs[key]} {velocity} {termination} | 來源 {point} {speed}{'%' if motion == 'J' else 'mm/sec'} {blend}"
        elif kind == 'context':
            is_tool = parts[0] == 'UTOOL_NUM'
            op_kind, target = ('set_tool', 'TOOL') if is_tool else ('set_frame', 'FRAME')
            gap('TODO_CALIBRATION_DATA', f'{parts[0]}={parts[1]} 不是目標工作站編號，不自動填入 {target}')
        elif (kind == 'wait' and Decimal('0.01') <= Decimal(parts[0]) <= Decimal('655.35')
              and not parts[0].partition('.')[2][2:].strip('0')):
            # Check original digits before Decimal arithmetic can round away a remainder.
            if '!' in text:
                body.append(f"' L{line} | {raw.strip()}")
            op_kind, target = 'wait_time', 'TIMER'
            duration = Decimal(parts[0]) * 1000
            candidate = f"' TIMER T={Decimal(parts[0]):.2f}"
        elif kind == 'io':
            output = parts[0] == 'DO'
            op_kind, target = ('set_output', 'DOUT') if output else ('wait_input', 'WAIT IN#')
            signal, state = f"{'DO' if output else 'DI'}[{parts[1]}]", parts[2] == 'ON'
            address, issue = resolve_io(io_map, 'FANUC', 'YASKAWA', signal, output)
            port = address or f'<{signal}映射>'
            gap('TODO_IO_VALIDATION' if address else 'TODO_IO_MAPPING', f'{signal} {issue}；保留 {parts[2]} 意圖')
            if output:
                candidate = f"' DOUT OT#({port}) {parts[2]}"
            else:
                candidate = f"' WAIT IN#({port})={parts[2]}"
        elif kind in {'jump', 'if_jump', 'label', 'register'}:
            gap('TODO_UNSUPPORTED_CONTROL_FLOW', 'v1.0 不轉換 JMP/LBL 或相關暫存器邏輯')
        else:
            gap('TODO_UNSUPPORTED_SYNTAX', 'v1.0 尚未支援此行，保留來源')

        if reasons:
            markers = ' '.join(dict.fromkeys(reason.split()[0] for reason in reasons))
            body.append(f"' L{line} {markers} | {raw.strip()}")
        if candidate:
            body.append(candidate)
        op = DraftOperation(op_kind, line, raw, source_point=point, source_signal=signal, value=state, duration_ms=duration,
                            target_signal=address if kind == 'io' else None)
        ops.append(op)
        instructions.append(InstructionPreview(op, target, tuple(reasons), candidate))

    validation = '目標點位、速度單位、工作站資料與控制器驗證未完成；此輸出不是原生 JBI'
    for line in [op.source_line for op in ops] or [1]:
        require('TODO_YRC_VALIDATION', validation, line)

    header = ["' DRAFT ONLY - NOT DEPLOYABLE", '/JOB', f'//NAME {name}']
    header += ["' /ATTR " + raw.strip() for _, raw in attrs if raw.strip()]
    header += ['//POS', '///NPOS 0,0,0,0,0,0', "' 目標點位尚未建立；不宣告 PULSE／RECTAN／RCONF 或猜 TOOL／FRAME。"]
    for key, native in points.items():
        if native is None:
            header.append(f"' /POS P[{key}]：來源定義不完整或不唯一")
            continue
        representation = 'Joint（來源角度，非脈波）' if native.kind == 'joint' else 'Cartesian（來源 XYZWPR，非目標 RCONF）'
        header.append(f"' /POS P[{key}] {representation}" + (f' → {refs[key]}（僅引用）' if key in refs else ''))
        header.extend(f"' /POS P[{key}] {raw.strip()}" for raw in native.raw.splitlines() if raw.strip())
    if not re.search(r'(?m)^/POS[ \t]*\r?$', script):
        header.append("' TODO_MISSING_POS：來源沒有 /POS")
    for key in sorted(base_used, key=int):
        z = number(points[key].values[2])
        header.append(f"' {bases[key]} 固定基準候選，來源 P[{key}] Cartesian Z={z} mm；未載入目標位置變數")
    header += ["' TODO_YRC_VALIDATION：不含經驗證的目標資料", '//INST', 'NOP']
    missing = tuple(MissingMapping(field, detail, tuple(sorted(lines))) for (field, detail), lines in grouped.items())
    return TargetCodePreview('FANUC', 'YASKAWA', '\n'.join([*header, *body, 'END']), tuple(ops), missing, tuple(instructions))
