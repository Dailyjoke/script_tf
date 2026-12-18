"""FANUC LS static analysis for reviewable, non-deployable ABB drafts.

The finite data-flow domain tracks types and proven zero rotations, never
folds conditional values, and converges even for loops that change a PR.
"""
import math
import re

from core.code_preview import DraftOperation, InstructionPreview, TargetCodePreview
from core.preview import MissingMapping
from core.io_draft import resolve_io
from core.abb_speeddata import linear_speed
from core.fanuc_pr_analysis import analyze_pr as _analyze, point_fact as _fact, pr_type as _pr_type
from core.fanuc_source import (
    NUM, REF, NativePoint, parse_positions,
    source_rows as _rows, classify_instruction as _classify,
)


def wpr_quaternion(w, p, r):
    w, p, r = (math.radians(v) / 2 for v in (w, p, r))
    cw, cp, cr = math.cos(w), math.cos(p), math.cos(r)
    sw, sp, sr = math.sin(w), math.sin(p), math.sin(r)
    return (cr*cp*cw+sr*sp*sw, cr*cp*sw-sr*sp*cw,
            cr*sp*cw+sr*cp*sw, sr*cp*cw-cr*sp*sw)


def _expression(text):
    """Small explicit grammar; never copy arbitrary FANUC syntax into RAPID."""
    token = r'(?:R\[\d+\]|' + NUM + r'|\(' + NUM + r'\))'
    if not re.fullmatch(token + r'(?:\s*[+\-*/]\s*' + token + r')*', text):
        return None
    return re.sub(r'R\[(\d+)\]', r'r\1', text)


def _condition(text):
    match = re.fullmatch(r'(.+?)\s*(<>|>=|<=|=|>|<)\s*(.+)', text)
    if not match:
        return None
    left, right = _expression(match[1].strip()), _expression(match[3].strip())
    return f'{left}{match[2]}{right}' if left is not None and right is not None else None


def _component_expression(text, register, component, field):
    reference = r'PR\[' + register + ',' + component + r'\]'
    token = r'(?:' + reference + r'|R\[\d+\]|' + NUM + r'|\(' + NUM + r'\))'
    if not re.fullmatch(token + r'(?:\s*[+\-*/]\s*' + token + r')*', text):
        return None
    text = re.sub(reference, f'pr{register}.{field}', text)
    return re.sub(r'R\[(\d+)\]', r'r\1', text)


def build_fanuc_abb_draft(script, fallback='MAIN', *, io_map=None, circles=None, abb_speeddata=None):
    rows, attrs = _rows(script)
    parsed = [_classify(text) for _, _, text in rows]
    points = parse_positions(script)
    original = re.search(r'^/PROG\s+(\S+)', script, re.M)
    original = original[1] if original else fallback or 'MAIN'
    name = re.sub(r'[^A-Za-z0-9_]', '_', original)[:24]
    if not re.match(r'^[A-Za-z]', name) or re.fullmatch(r'(?:p|pr|r)\d+', name, re.I) or name.lower() in {'module', 'proc', 'endproc', 'endmodule', 'var', 'pers', 'const', 'goto', 'if', 'then', 'else', 'endif', 'test', 'for', 'while', 'return', 'num', 'robtarget', 'jointtarget', 'tooldata', 'wobjdata', 'movej', 'movel', 'moveabsj', 'offs', 'reltool', 'waittime'}:
        name = 'src_' + name
    labels = {}
    for index, (kind, g) in enumerate(parsed):
        if kind == 'label':
            labels.setdefault(g[0], []).append(index)
    incoming = _analyze(rows, parsed, points, labels)
    unsafe_scope = len(re.findall(r'^/PROG\b', script, re.M)) > 1 or any(
        kind == 'unsupported' and re.match(r'(?:IF|ELSE|ENDIF|SELECT|TEST|FOR|WHILE|PROC|ENDPROC)\b', text)
        for (_, _, text), (kind, _) in zip(rows, parsed))
    # All generated identifiers share one case-insensitive namespace.
    used = {name.lower(), (name + '_DRAFT').lower()}
    used.update('r' + m[1] for m in re.finditer(r'\bR\[(\d+)\]', script))
    used.update('pr' + m[1] for m in re.finditer(r'PR\[(\d+)', script))
    used.update('p' + key for key in points)
    label_names = {}
    for key in labels:
        candidate = 'lbl_' + key
        while candidate.lower() in used:
            candidate += '_'
        used.add(candidate.lower())
        label_names[key] = candidate
    grouped, instructions, ops, body = {}, [], [], []
    declarations = []
    for key, point in points.items():
        if point:
            typ = 'robtarget' if point.kind == 'cartesian' else 'jointtarget'
            declarations.append(f'! VAR {typ} p{key}; TODO_TARGET_POS')
            declarations.extend('! ' + line.strip() for line in point.raw.splitlines() if line.strip())
            if point.kind == 'cartesian':
                q = ','.join(f'{v:.8g}' for v in wpr_quaternion(*point.values[3:]))
                declarations.append(f'! p{key} source OrientZYX(R,P,W)=[{q}]; TODO_CONFDATA')
    for index, ((line, raw, text), (kind, g)) in enumerate(zip(rows, parsed)):
        if circles and line in circles:
            if item := circles[line]:
                instructions.append(item)
                ops.append(item.operation)
                body.extend(item.code.splitlines())
                for reason in item.missing:
                    grouped.setdefault("TODO_ARC "+reason, []).append(line)
            continue
        reasons, candidate = [], None
        if kind == 'comment':
            body.append('! ' + g[0])
            continue
        if kind == 'assign':
            typ, errors = _pr_type(frozenset({_fact(points.get(g[2]))}) if g[1] == 'P' else (incoming[index] or {}).get(g[2]))
            reasons.extend(errors)
            if typ:
                candidate = f'pr{g[0]} := {g[1].lower()}{g[2]};'
                reasons.append('TODO_TARGET_POS')
        elif kind == 'component':
            typ, errors = _pr_type((incoming[index] or {}).get(g[0]))
            reasons.extend(errors)
            field = None
            if typ == 'cartesian' and 1 <= int(g[1]) <= 3:
                field = 'trans.' + 'xyz'[int(g[1])-1]
            elif typ == 'joint' and 1 <= int(g[1]) <= 6:
                field = 'robax.rax_' + g[1]
            if field:
                rhs = _component_expression(g[2], g[0], g[1], field)
                if rhs is not None:
                    candidate = f'pr{g[0]}.{field} := {rhs};'
                    reasons.append('TODO_AXIS_MAPPING')
            if candidate is None and not errors:
                reasons.append('TODO_PR_COMPONENT_SEMANTICS')
        elif kind == 'move':
            motion, ref, key, speed, unit, blend, offset, offset_id = g
            typ, errors = (_pr_type((incoming[index] or {}).get(key)) if ref == 'PR' else
                           (points[key].kind, []) if points.get(key) else (None, ['TODO_MISSING_POS']))
            reasons.extend(errors)
            command = 'MoveL' if motion == 'L' else 'MoveAbsJ' if typ == 'joint' else 'MoveJ' if typ == 'cartesian' else 'MoveJ/MoveAbsJ'
            if motion == 'L' and typ == 'joint':
                reasons.append('ERR_UNSUPPORTED_L_JOINT')
            target = ref.lower() + key
            if offset:
                facts = (incoming[index] or {}).get(offset_id)
                offset_type, errors = _pr_type(facts)
                reasons.extend(errors)
                if offset_type == 'joint':
                    reasons.append('ERR_OFFSET_PR_NOT_CARTESIAN')
                elif offset_type == 'cartesian':
                    if not all(all(f.zero_rotation) for f in facts):
                        reasons.append('TODO_OFFSET_ROTATION')
                    else:
                        reasons.append('TODO_OFFSET_FRAME')
                        func = 'RelTool' if offset == 'Tool_Offset' else 'Offs'
                        target = f'{func}({target},pr{offset_id}.trans.x,pr{offset_id}.trans.y,pr{offset_id}.trans.z)'
            velocity = '<速度>'
            provenance = None
            if motion == 'L' and unit == 'mm/sec':
                resolved = linear_speed(speed, abb_speeddata)
                velocity, provenance = resolved.operand, resolved.provenance
                if resolved.issue:
                    reasons.append(resolved.issue)
            zone = '<區域>'
            if not provenance:
                reasons.append('TODO_SPEED_ZONE')
            reasons.append(f'TODO_APPROXIMATION 來源 {blend}，目標區域待映射')
            reasons.extend(['TODO_TARGET_POS', 'TODO_CALIBRATION_DATA'])
            if typ == 'cartesian':
                reasons.append('TODO_CONFDATA')
            if not any(r.startswith('ERR_') or r in {'TODO_OFFSET_ROTATION','TODO_MISSING_PR','TODO_PR_PARTIAL_INIT','TODO_PR_TYPE_CONFLICT'} for r in reasons):
                state = incoming[index] or {}
                tools, frames = state.get('@tool', ()), state.get('@frame', ())
                tool = next(iter(tools)) if len(tools) == 1 else 'unknown'
                frame = next(iter(frames)) if len(frames) == 1 else 'unknown'
                wobj = '' if command == 'MoveAbsJ' else f'\\WObj:=wobj_UF{frame}_TODO'
                candidate = f'{command} {target},{velocity},{zone},t_UT{tool}_TODO{wobj};'
                if provenance:
                    candidate += ' ! ' + provenance
            else:
                candidate = None
        elif kind == 'wait' and float(g[0]) >= 0:
            candidate = f'WaitTime {g[0]};'
        elif kind == 'io':
            direction = 'DO' if g[0] == 'DO' else 'DI'
            signal = f'{direction}[{g[1]}]'
            address, issue = resolve_io(io_map, 'FANUC', 'ABB', signal, direction == 'DO')
            port = address or f'TODO_{direction}_{g[1]}'
            candidate = f'{"SetDO" if direction == "DO" else "WaitDI"} {port},{int(g[2] == "ON")};'
            if io_map is None:
                reasons.append('TODO_IO_MAPPING')
            else:
                reasons.append(('TODO_IO_VALIDATION ' if address else 'TODO_IO_MAPPING ') + issue)
        elif kind == 'context':
            candidate = f'! {text}; TODO_CALIBRATION_DATA'
            reasons.append('TODO_CALIBRATION_DATA')
        elif kind in {'jump', 'if_jump', 'label'}:
            key = g[-1]
            definitions = labels.get(key, [])
            if unsafe_scope:
                reasons.append('ERR_LABEL_SCOPE')
            elif not definitions:
                reasons.append(f'ERR_LABEL_NOT_FOUND LBL[{key}]')
            elif len(definitions) > 1:
                reasons.append(f'ERR_DUPLICATE_LABEL LBL[{key}] lines ' + ','.join(str(rows[i][0]) for i in definitions))
            elif kind == 'label':
                candidate = label_names[key] + ':'
            else:
                candidate = f'GOTO {label_names[key]};'
                if kind == 'if_jump':
                    condition = _condition(g[0])
                    candidate = f'IF {condition} {candidate}' if condition else None
        elif kind == 'register':
            expr = _expression(g[1])
            if expr is not None:
                candidate = f'r{g[0]} := {expr};'
        elif kind == 'end':
            candidate = 'RETURN;'
        if candidate is None and not reasons:
            reasons.append('TODO_UNSUPPORTED_SYNTAX')
        if unsafe_scope:
            reasons.append('TODO_PROGRAM_SCOPE 結構化區塊或多程序尚未解析')
        if original != name:
            reasons.append(f'TODO_SOURCE_NAME {original} → {name}')
        # Candidates requiring mappings are comments, never executable guesses.
        code = ('! ' + candidate if reasons and candidate and not candidate.startswith('!') else candidate)
        if code is None:
            code = '! ' + ' '.join(reasons) + ' | ' + text
        if reasons and candidate is not None:
            body.append('! L' + str(line) + ' ' + ' '.join(reasons) + ' | ' + text)
        elif candidate is None:
            code = '! L' + str(line) + ' ' + ' '.join(reasons) + ' | ' + text
        body.append(code)
        for reason in reasons:
            grouped.setdefault(reason, []).append(line)
        op_kind = ('joint' if g[0] == 'J' else 'linear') if kind == 'move' else 'wait_time' if kind == 'wait' else kind
        op = DraftOperation(op_kind, line, raw, source_point=(g[1] + '[' + g[2] + ']') if kind == 'move' else None,
                            duration_ms=float(g[0]) * 1000 if kind == 'wait' else None)
        if kind == 'io':
            op = DraftOperation('set_output' if direction == 'DO' else 'wait_input', line, raw,
                                source_signal=signal, value=g[2]=='ON', target_signal=address)
        ops.append(op)
        instructions.append(InstructionPreview(op, command if kind == 'move' else kind, tuple(reasons), None if kind == 'context' else code))
    # PR lifetime is unresolved, so these declarations stay non-executable.
    executable_source = '\n'.join(text.split('!', 1)[0] for _, _, text in rows if not text.startswith('!'))
    pr_ids = sorted({m[1] for m in re.finditer(r'PR\[(\d+)', executable_source)}, key=int)
    for key in pr_ids:
        types = {fact.kind for state in incoming if state for fact in state.get(key, ()) if fact}
        typ = 'robtarget' if types == {'cartesian'} else 'jointtarget' if types == {'joint'} else '<型別>'
        declarations.append(f'! VAR/PERS {typ} pr{key}; TODO_PR_LIFETIME')
    registers = sorted({m[1] for m in re.finditer(r'\bR\[(\d+)\]', '\n'.join(text for _, _, text in rows if not text.startswith('!')))}, key=int)
    declarations.extend(f'! VAR num r{key}; TODO_REGISTER_LIFETIME' for key in registers)
    header = [f'MODULE {name}_DRAFT', '    ! DRAFT ONLY - NOT DEPLOYABLE']
    header.extend('    ! ' + raw for _, raw in attrs)
    header.extend('    ' + text for text in declarations)
    code = '\n'.join([*header, f'    PROC {name}()', *('        ' + text for text in body), '    ENDPROC', 'ENDMODULE'])
    if original != fallback or re.search(r'^/PROG\b', script, re.M) or any(k not in {'wait', 'comment'} for k, _ in parsed):
        grouped['TODO_CONTROLLER_VALIDATION ABB 機型、RobotWare、目標點位、工具／工件座標、I/O 對照、RobotStudio 驗證未完成'] = [line for line, _, _ in rows] or [1]
    for key in pr_ids:
        grouped[f'TODO_PR_LIFETIME PR[{key}] VAR/PERS 生命週期與共享需求未確認'] = [line for line, _, text in rows if re.search(r'PR\[' + key + r'(?:,|\])', text)]
    for key in registers:
        grouped[f'TODO_REGISTER_LIFETIME R[{key}] 未提供程序外輸入／持久性契約'] = [line for line, _, text in rows if f'R[{key}]' in text]
    missing = tuple(MissingMapping(reason.split()[0], reason, tuple(sorted(set(lines)))) for reason, lines in grouped.items())
    return TargetCodePreview('FANUC', 'ABB', code, tuple(ops), missing, tuple(instructions))
