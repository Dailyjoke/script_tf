"""FANUC to Expert KRL v1.2 text drafts. No target values are commissioned.

Motion, calibration and I/O candidates remain comments. Only literal time
waits can stand alone. PR candidates preserve source assignment order;
proven pure translations can use FRAME candidates; jumps stay source-only.
"""
from decimal import Decimal
import re

from core.code_preview import DraftOperation, InstructionPreview, TargetCodePreview, number
from core.fanuc_source import NUM, classify_instruction, parse_positions, source_rows
from core.fanuc_pr_analysis import analyze_pr, pr_type
from core.preview import MissingMapping
from core.io_draft import resolve_io


def linear_speed(speed):
    """Keep at least two decimals without rounding away small source speeds."""
    text = number(Decimal(speed) / 1000)
    whole, _, fraction = text.partition('.')
    return whole + '.' + fraction.ljust(2, '0')


def _pr_assignment(parts, state, points):
    """Determine the RHS type at this write, not the old destination type."""
    if state is None:
        return None, None, ['TODO_UNREACHABLE']
    _, source_kind, source = parts
    if source_kind == 'P':
        point = points.get(source)
        return (point.kind, f'XP{source}', []) if point else (None, None, ['TODO_MISSING_POS'])
    typ, errors = pr_type(state.get(source))
    return typ, f'PR{source}', errors


def _pr_component(parts, typ):
    """Only spell a third-component constant write or self increment.

    Z/A3 are mapping candidates, never a conversion of target axis values.
    Other components and numeric-register expressions remain unsupported.
    """
    key, component, rhs = parts
    if component != '3':
        return None
    field, unit = ('Z', 'mm') if typ == 'cartesian' else ('A3', 'deg')
    member = f'PR{key}.{field}'
    operation = re.fullmatch(r'PR\[' + re.escape(key) + r',3\]\s*([+-])\s*(' + NUM + r')', rhs)
    if operation:
        delta = Decimal(operation[2]) * (1 if operation[1] == '+' else -1)
        sign = '+' if delta >= 0 else '-'
        expression = f'{member} {sign} {number(abs(delta))}'
        hint = f'來源第 3 分量 {sign}{number(abs(delta))} {unit}'
    elif re.fullmatch(NUM, rhs):
        expression = number(Decimal(rhs))
        hint = f'來源第 3 分量 {expression} {unit}'
    else:
        return None
    return f'; {member} = {expression} ; {hint}，目標軸向／單位待核對'


def _offset_frames(line, point_key, offset_key, modifier, speed, blend):
    """Project the nominal E6POS and translation into FRAME, not S/T or external axes."""
    nominal, delta, result = (f'F_POS_L{line}', f'F_OFF_L{line}', f'F_TGT_L{line}')
    left, right = (nominal, delta) if modifier == 'Tool_Offset' else (delta, nominal)
    rows = [f'; DECL FRAME {nominal}, {delta}, {result} ; 僅供審查，FRAME 不含 S/T']
    rows += [f'; {nominal}.{axis} = XP{point_key}.{axis}' for axis in 'XYZABC']
    rows += [f'; {delta}.{axis} = PR{offset_key}.{axis}' for axis in 'XYZ']
    rows += [f'; {delta}.{axis} = 0' for axis in 'ABC']
    rows += [
        f'; {result} = {left} : {right} ; 以指定目標點計算新絕對終點',
        f'; $VEL.CP = {linear_speed(speed)} ; 來源 {speed} mm/s，實際速度待核對',
        f'; LIN {result} ; 來源 {blend}，只保留單筆絕對 LIN',
    ]
    return '\n'.join(rows)


def build_fanuc_kuka_draft(script, fallback='MAIN', *, io_map=None, circles=None):
    rows, attrs = source_rows(script)
    points = parse_positions(script)
    parsed = [classify_instruction(text) for _, _, text in rows]
    labels = {}
    for index, (kind, parts) in enumerate(parsed):
        if kind == 'label':
            labels.setdefault(parts[0], []).append(index)
    incoming = analyze_pr(rows, parsed, points, labels)
    match = re.search(r'^/PROG\s+(\S+)', script, re.M)
    original = match[1] if match else fallback or 'MAIN'
    name = re.sub(r'[^A-Za-z0-9_]', '_', original)
    if not re.match(r'^[A-Za-z]', name):
        name = 'src_' + name
    module = name + '_DRAFT'
    multiple_programs = len(re.findall(r'^/PROG\b', script, re.M)) > 1
    pr_scope_unknown = multiple_programs or len(re.findall(r'^/MN\s*$', script, re.M)) > 1
    grouped, ops, instructions, body = {}, [], [], []
    referenced = {}
    first_motion = True

    def require(field, description, line):
        grouped.setdefault((field, description), []).append(line)

    for index, ((line, raw, text), (kind, g)) in enumerate(zip(rows, parsed)):
        if circles and line in circles:
            if item := circles[line]:
                instructions.append(item)
                ops.append(item.operation)
                body.extend(item.code.splitlines())
                for reason in item.missing:
                    require("TODO_ARC", reason, line)
            continue
        if kind == 'comment':
            body.append('; ' + g[0])
            continue
        reasons, candidate, target = [], None, '未支援指令'
        op_kind, point, signal, value, duration = 'unsupported', None, None, None, None

        def missing(field, detail=''):
            reason = field + ((' ' + detail) if detail else '')
            reasons.append(reason)
            require(field, reason, line)

        if multiple_programs:
            missing('TODO_PROGRAM_SCOPE', 'v1.0 僅處理單一來源程序')
        elif kind == 'move':
            motion, ref, key, speed, unit, blend, offset, offset_id = g
            point = f'{ref}[{key}]'
            target = 'PTP' if motion == 'J' else 'LIN'
            if offset:
                # Positive support is deliberately narrow; never fall back to nominal motion.
                state = incoming[index]
                facts = state.get(offset_id) if state is not None else None
                offset_type, errors = pr_type(facts)
                native = points.get(key) if ref == 'P' else None
                if pr_scope_unknown:
                    missing('TODO_PROGRAM_SCOPE', '偏移僅支援單一來源程序')
                for error in errors:
                    missing(error, f'偏移 PR[{offset_id}] 的完整初始化或型別未能證明')
                if offset_type == 'joint':
                    missing('ERR_OFFSET_PR_NOT_CARTESIAN', f'PR[{offset_id}] 為關節角度，不能當作直角偏移')
                if offset_type == 'cartesian' and not all(all(fact.zero_rotation) for fact in facts):
                    missing('TODO_OFFSET_ROTATION', f'PR[{offset_id}] 的三個旋轉分量不全為已證明的零')
                if motion != 'L' or ref != 'P' or unit != 'mm/sec' or Decimal(speed) <= 0:
                    missing('TODO_OFFSET_MOTION_SCOPE', '僅支援 LIN 候選：固定 P[n]、正的直線速度 mm/sec')
                elif native is None:
                    missing('TODO_MISSING_POS', f'{point} 缺完整且唯一的 GP1 直角點位')
                elif native.kind != 'cartesian':
                    missing('ERR_UNSUPPORTED_LIN_AXIS', f'{point} 為 Joint，不產生 FRAME 偏移候選')
                if reasons:
                    missing('TODO_UNSUPPORTED_OFFSET', '不產生偏移候選；保留完整來源運動')
                else:
                    referenced.setdefault(key, native)
                    op_kind = 'linear'
                    frame = '工具（目標點局部軸）' if offset == 'Tool_Offset' else '工件／基座'
                    missing('TODO_OFFSET_FRAME', f'{frame}純平移候選；現場參考座標未核對')
                    missing('TODO_TARGET_POS', f'{point} 與 PR[{offset_id}] 尚未對照目標位置資料')
                    missing('TODO_PR_LIFETIME', f'PR[{offset_id}] 的資料生命週期與共享需求未確認')
                    missing('TODO_CALIBRATION_DATA', '來源 UF/UT 與 $BASE／$TOOL、TCP 等需標定')
                    missing('TODO_KUKA_ST', 'FRAME 不含 S/T 或外部軸；LIN 的起始組態與路徑待驗證')
                    missing('TODO_CP_SPEED_VALIDATION', '線速度只做單位換算，實際路徑與速度待驗證')
                    if first_motion:
                        missing('TODO_START_CONFIGURATION', '首運動組態未核對；不新增起始運動')
                    if blend.startswith('CNT'):
                        missing('TODO_APPROXIMATION', f'保留來源 {blend}，不猜目標逼近參數')
                    else:
                        missing('TODO_APPROXIMATION', '來源 FINE 精確停止意圖，目標停止策略待映射')
                    candidate = _offset_frames(line, key, offset_id, offset, speed, blend)
            elif (motion == 'L' and unit != 'mm/sec') or (motion == 'J' and unit != '%') or Decimal(speed) < 0 or (unit == '%' and Decimal(speed) > 100):
                missing('TODO_UNSUPPORTED_SYNTAX', '來源運動速度語法／範圍未支援')
            else:
                op_kind = 'joint' if motion == 'J' else 'linear'
                pr_errors = []
                if ref == 'PR':
                    state = incoming[index]
                    typ, pr_errors = pr_type(state.get(key) if state is not None else None)
                    if pr_scope_unknown:
                        pr_errors = ['TODO_PROGRAM_SCOPE']
                    for error in pr_errors:
                        missing(error, f'{point} 的完整初始化與型別未能證明')
                    if not pr_errors:
                        missing('TODO_PR_LIFETIME', f'{point} 的資料生命週期與共享需求未確認')
                else:
                    native = points.get(key)
                    referenced.setdefault(key, native)
                    typ = native.kind if native else None
                    if native is None:
                        missing('TODO_MISSING_POS', f'{point} 缺完整且唯一的 GP1 點位；不猜 E6AXIS/E6POS')
                if motion == 'L' and typ == 'joint':
                    missing('ERR_UNSUPPORTED_LIN_AXIS', f'{point} 為 Joint；需確認 Cartesian 目標，不改成 PTP')
                elif typ:
                    target_point = f'PR{key}' if ref == 'PR' else f'XP{key}'
                    missing('TODO_TARGET_POS', f'{point} → {target_point}；目標教點／軸向與外部軸映射未核對')
                missing('TODO_CALIBRATION_DATA', '來源 UF/UT 與 $BASE/$TOOL、TCP、工具方向及 $LOAD 均待核對')
                if typ == 'cartesian':
                    missing('TODO_KUKA_ST', 'PTP 的目標 S/T 待目標運動學核對；LIN 不以端點 S/T 選組態，起始組態與路徑仍待驗證')
                if first_motion:
                    missing('TODO_START_CONFIGURATION', '首運動組態／完整目標未核對；不補起始運動')
                if motion == 'J':
                    missing('TODO_PTP_SPEED', f'來源 {speed}% 保留，不設定 $VEL_AXIS[]')
                if blend.startswith('CNT'):
                    missing('TODO_APPROXIMATION', f'來源 {blend}；PTP/LIN 與前後運動的混合銜接及預進待確認，不換算 $APO 參數')
                else:
                    missing('TODO_APPROXIMATION', '來源 FINE 精確停止意圖，目標停止策略待映射')
                if not pr_errors and not any(reason.startswith('ERR_') for reason in reasons):
                    hints = f'來源 {speed}{unit} {blend}'
                    hints += '；精確停止意圖' if blend == 'FINE' else '；銜接待確認'
                    target_point = f'PR{key}' if ref == 'PR' else f'XP{key}'
                    motion_code = f'; {target} {target_point} ; {hints}'
                    if motion == 'L':
                        converted = linear_speed(speed)
                        missing('TODO_CP_SPEED_VALIDATION', f'{speed} mm/s → {converted} m/s 僅為指令值換算，非實際速度／週期驗證')
                        candidate = f'; $VEL.CP = {converted} ; {speed} mm/s → {converted} m/s\n{motion_code}'
                    else:
                        candidate = motion_code
            first_motion = False
        elif kind == 'wait' and Decimal(g[0]) >= 0:
            op_kind, target = 'wait_time', 'WAIT SEC'
            duration = Decimal(g[0]) * 1000
            candidate = f'WAIT SEC {number(Decimal(g[0]))}'
        elif kind == 'io':
            output = g[0] == 'DO'
            op_kind, target = ('set_output', '$OUT') if output else ('wait_input', 'WAIT FOR $IN')
            direction = 'DO' if output else 'DI'
            signal, value = f'{direction}[{g[1]}]', g[2] == 'ON'
            state = 'TRUE' if value else 'FALSE'
            address, issue = resolve_io(io_map, 'FANUC', 'KUKA', signal, output)
            port = address or f'<{signal}映射>'
            candidate = (f'; $OUT[{port}] = {state}' if output else
                         f'; WAIT FOR $IN[{port}] == {state}')
            missing('TODO_IO_VALIDATION' if address else 'TODO_IO_MAPPING', f'{signal} {issue}；保留 {g[2]} 意圖')
            missing('TODO_IO_TIMING', '一般 $OUT／WAIT 涉及預進停止；切換時序仍待驗證')
        elif kind == 'context':
            tool = g[0] == 'UTOOL_NUM'
            op_kind, target = ('set_tool', '$TOOL') if tool else ('set_frame', '$BASE')
            missing('TODO_CALIBRATION_DATA', f'{g[0]}={g[1]} → {target} 待標定；來源號碼不是目標資料表索引')
            candidate = f'; {text} → {target} <待確認> ; TODO_CALIBRATION_DATA'
        elif kind in {'assign', 'component'}:
            op_kind, point = kind, f'PR[{g[0]}]'
            target = 'PR 整筆賦值' if kind == 'assign' else 'PR 第 3 分量'
            state = incoming[index]
            if kind == 'assign':
                typ, origin, errors = _pr_assignment(g, state, points)
            else:
                typ, errors = pr_type(state.get(g[0]) if state is not None else None)
            if pr_scope_unknown:
                errors = ['TODO_PROGRAM_SCOPE']
            for error in errors:
                missing(error, f'{point} 的整筆來源、可達路徑或型別未能證明')
            if not errors:
                if kind == 'assign':
                    target_type = 'E6POS' if typ == 'cartesian' else 'E6AXIS'
                    candidate = f'; DECL {target_type} PR{g[0]} ; 此寫入的型別候選，生命週期待確認\n; PR{g[0]} = {origin}'
                    if g[1] == 'P':
                        referenced.setdefault(g[2], points[g[2]])
                else:
                    candidate = _pr_component(g, typ)
                    if candidate is None:
                        missing('TODO_PR_COMPONENT_SEMANTICS', '僅支援已完整初始化 PR 的第 3 分量常數或同分量加減常數')
                if candidate:
                    missing('TODO_PR_LIFETIME', f'{point} 的資料生命週期與共享需求未確認')
                    missing('TODO_TARGET_POS', '來源點值不是已核對的 KUKA 點位，不填入目標軸角或 S/T')
                    missing('TODO_CALIBRATION_DATA', '來源與目標的工具／座標系尚未標定對照')
                    if kind == 'component':
                        missing('TODO_AXIS_MAPPING', '來源 Z 或 J3 不保證與目標 Z 或 A3 同軸同號')
        elif kind in {'jump', 'if_jump', 'label'}:
            missing('TODO_UNSUPPORTED_CONTROL_FLOW', 'v1.0 不轉換 JMP/LBL')
        else:
            # Includes extended/unrecognized motion syntax, never prefix-match.
            if re.search(r'\b(?:Tool_Offset|Offset)\b', text, re.I):
                missing('TODO_UNSUPPORTED_OFFSET', '偏移語法未支援；保留完整來源運動')
            else:
                missing('TODO_UNSUPPORTED_SYNTAX', 'v1.0 未支援，保留原指令')

        if original != name:
            missing('TODO_SOURCE_NAME', f'{original} → {name}')
        if reasons:
            codes = list(dict.fromkeys(reason.split()[0] for reason in reasons))
            body.append(f'; L{line} {" ".join(codes)} | {text}')
        if candidate:
            body.extend(candidate.splitlines())
        op = DraftOperation(op_kind, line, raw, source_point=point, source_signal=signal,
                            target_signal=address if kind == 'io' else None,
                            value=value, duration_ms=duration)
        ops.append(op)
        instructions.append(InstructionPreview(op, target, tuple(reasons),
                                               None if op_kind in {'set_tool', 'set_frame'} else candidate))

    header = [f'DEF {module}()', '    ; 文字草稿，不可部署']
    header.extend('    ; /ATTR ' + raw.strip() for _, raw in attrs)
    if referenced and not re.search(r'^/POS\s*$', script, re.M):
        header.append('    ; /POS 缺失：' + '、'.join('XP' + key for key in referenced) + ' 為來源點位引用，非已示教的 KUKA 點位')
    for key, native in referenced.items():
        if native:
            typ = 'E6AXIS' if native.kind == 'joint' else 'E6POS'
            header.append(f'    ; DECL {typ} XP{key} ; 型別候選，未填目標值')
            header.extend('    ; /POS P[' + key + '] ' + line.strip() for line in native.raw.splitlines() if line.strip())
            if native.kind == 'cartesian':
                w, p, r = native.values[3:]
                header.append(f'    ; XP{key} 同基準 ABC 表示候選 A={number(r)}, B={number(p)}, C={number(w)}；非 $BASE/$TOOL 映射，S/T 未核對')
    if re.search(r'^/PROG\b', script, re.M) or any(op.kind != 'wait_time' for op in ops):
        for line, _, _ in rows:
            require('TODO_KSS_VALIDATION', 'TODO_KSS_VALIDATION 目標 KUKA 機型、KSS、教點、標定、起始組態、路徑與 I/O 未驗證', line)
    code = '\n'.join([*header, *('    ' + text for text in body), 'END'])
    missing_items = tuple(MissingMapping(field, description, tuple(sorted(set(lines))))
                          for (field, description), lines in grouped.items())
    return TargetCodePreview('FANUC', 'KUKA', code, tuple(ops), missing_items, tuple(instructions))
