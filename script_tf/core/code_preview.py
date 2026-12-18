"""Target syntax drafts and mapping reports from the same IR operations.

Draft text is not an export authorization. Missing values remain short markers.
"""
from dataclasses import dataclass, replace
from decimal import Decimal
import re

from core.ir import (
    CommentAction, IRProgram, MotionType, MoveAction, SetIOAction,
    SetNamedDigitalOutputAction, SetLogicalOutputAction, SetToolAction, SetBaseAction,
    RawAction, TeachingType, UnsupportedOffsetAction, WaitIOAction, WaitNamedDigitalInputAction, WaitTimeAction,
)
from core.preview import MissingMapping, build_yaskawa_preview, format_source_lines
from core.io_draft import resolve_io
from core.wait_timeout import guard_timed_waits
from core.arc import arc_note
from core.termination import describe
from core.abb_speeddata import linear_speed as abb_linear_speed
from core.frames import frame_notes, comparison_notes
from core.ir import ArcAction
from core.yaskawa_speed import target_note, target_v, validate_v_unit

SUPPORTED_SOURCES = {"YASKAWA", "ABB", "KUKA", "FANUC", "RUBY"}
SUPPORTED_TARGETS = {"FANUC", "ABB", "KUKA", "RUBY", "YASKAWA"}
COMMENT_PREFIXES = {"FANUC": "!", "ABB": "!", "KUKA": ";", "RUBY": "//", "YASKAWA": "'"}


def number(value) -> str:
    text = format(Decimal(str(value)), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


@dataclass(frozen=True)
class DraftOperation:
    kind: str
    source_line: int
    source_text: str
    source_point: str | None = None
    source_signal: str | None = None
    value: bool | None = None
    duration_ms: float | None = None
    teaching_type: TeachingType = TeachingType.UNKNOWN
    yaskawa_v: str | None = None
    target_signal: str | None = None


@dataclass(frozen=True)
class InstructionPreview:
    operation: DraftOperation
    target_instruction: str
    missing: tuple[str, ...]
    code: str | None

    @property
    def status(self):
        if self.operation.kind in {"set_tool", "set_frame"}:
            return "待映射"
        return "未支援" if self.code is None else "待映射" if self.missing else "已轉換"


@dataclass(frozen=True)
class TargetCodePreview:
    source_brand: str
    target_brand: str
    code: str
    operations: tuple[DraftOperation, ...]
    missing: tuple[MissingMapping, ...]
    instructions: tuple[InstructionPreview, ...]
    unchanged: bool = False

    @property
    def displayed_count(self):
        return sum(item.code is not None for item in self.instructions)

    @property
    def label(self):
        if self.unchanged:
            return "無修改"
        return f"{self.target_brand} 程式碼草稿｜{self.displayed_count}/{len(self.instructions)} 條｜不可部署"

    def report(self):
        if self.unchanged:
            return "無修改"
        lines = [self.label, "草稿可複製審查；有缺項或未支援指令時不能正式匯出或上機。"]
        for item in self.instructions:
            lines.append(f"L{item.operation.source_line} → {self.target_brand} {item.target_instruction}：{item.status}")
            lines.append(f"  原值：{item.operation.source_text.strip()}")
            if item.code:
                lines.append(f"  → {item.code}")
            if item.missing:
                lines.append("  " + "；".join(item.missing) + " -- 此指令無法自動轉換，需人工確認")
        lines.append("缺項合併摘要：")
        lines.extend(f"- {m.description}；影響 {format_source_lines(m.source_lines)}" for m in self.missing)
        lines.append("來源註解不執行；保留原位置並改用目標品牌的註解格式。註解中的 DOUT／WAIT 不會轉成 I/O。未使用 AI 補值。")
        return "\n".join(lines)


def target_instruction(kind: str, target: str) -> str:
    return {
        "FANUC": {"joint": "J", "linear": "L", "wait_time": "WAIT", "set_output": "DO", "wait_input": "WAIT DI"},
        "ABB": {"joint": "MoveJ", "linear": "MoveL", "wait_time": "WaitTime", "set_output": "SetDO", "wait_input": "WaitDI"},
        "KUKA": {"joint": "PTP", "linear": "LIN", "wait_time": "WAIT SEC", "set_output": "$OUT", "wait_input": "WAIT FOR $IN"},
        "RUBY": {"joint": "MOVE_POINT", "axis_joint": "MOVE_JOINT", "linear": "MOVE_LINE", "wait_time": "DELAY", "set_output": "SET O", "wait_input": "WAITFOR I"},
        "YASKAWA": {"joint": "MOVJ", "linear": "MOVL", "wait_time": "TIMER", "set_output": "DOUT", "wait_input": "WAIT IN#"},
    }[target].get(kind, {
        "set_tool": {"FANUC": "UTOOL_NUM", "ABB": "tooldata", "KUKA": "$TOOL", "RUBY": "TOOL", "YASKAWA": "TOOL"}[target],
        "set_frame": {"FANUC": "UFRAME_NUM", "ABB": "wobjdata", "KUKA": "$BASE", "RUBY": "BASE", "YASKAWA": "FRAME"}[target],
    }.get(kind, "未支援指令"))


def render_complete_operation(op: DraftOperation, target: str) -> str | None:
    # There is no reviewed target motion/I/O context yet. Never create a
    # partially filled instruction. A future resolver must supply full data.
    if op.kind == "wait_time":
        duration = Decimal(str(op.duration_ms))
        if not duration.is_finite() or duration < 0:
            return None
        seconds = number(Decimal(str(op.duration_ms)) / 1000)
        return {"FANUC": f"WAIT {seconds}(sec) ;", "ABB": f"WaitTime {seconds};",
                 "KUKA": f"WAIT SEC {seconds}", "RUBY": f"DELAY {number(op.duration_ms)}",
                 "YASKAWA": f"TIMER T={seconds}"}[target]
    return None


def render_draft_operation(op: DraftOperation, target: str, *, abb_speed="<速度>") -> str | None:
    if op.kind == "wait_time":
        return render_complete_operation(op, target)
    point = f"<點:{op.source_point or '未具名'}>"
    if op.kind in {"joint", "linear"}:
        joint = op.kind == "joint"
        if target == "FANUC":
            return f"{'J' if joint else 'L'} P[{point}] <速度>{'%' if joint else 'mm/sec'} <停止方式> ;"
        if target == "ABB":
            speed = "<速度>" if joint else abb_speed
            return f"{'MoveJ' if joint else 'MoveL'} {point},{speed},<區域>,<工具>\\WObj:=<座標系>;"
        if target == "KUKA":
            return f"{'PTP' if joint else 'LIN'} {point} <運動設定>"
        if target == "YASKAWA":
            speed = "VJ=<速度>" if joint else f"V={op.yaskawa_v or '<速度>'}"
            return f"{'MOVJ' if joint else 'MOVL'} {point} {speed} <銜接策略>"
        if joint:
            axis = op.teaching_type == TeachingType.AXIS
            return f"{'MOVE_JOINT' if axis else 'MOVE_POINT'} <{'Axis' if axis else 'Pose'}點:{op.source_point or '未具名'}> VEL=<速度>"
        return f"MOVE_LINE {point} VEL=<速度>"
    if op.kind in {"set_output", "wait_input"} and type(op.value) is bool:
        output = op.kind == "set_output"
        direction = "輸出" if output else "輸入"
        signal = op.target_signal or f"<{direction}:{op.source_signal}>"
        state = "ON" if op.value else "OFF"
        if target == "FANUC":
            return f"{'DO' if output else 'WAIT DI'}[{signal}]={state} ;"
        if target == "ABB":
            return f"{'SetDO' if output else 'WaitDI'} {signal},{int(op.value)};"
        if target == "KUKA":
            return f"{'$OUT' if output else 'WAIT FOR $IN'}[{signal}]{'=' if output else '=='}{'TRUE' if op.value else 'FALSE'}"
        if target == "YASKAWA":
            return f"DOUT OT#({signal}) {state}" if output else f"WAIT IN#({signal})={state}"
        return f"{'SET O' if output else 'WAITFOR I'}<{direction}編號:{op.source_signal}>{'=' if output else '=='}{state}"
    return None


def arc_previews(program, target, unit):
    """One instruction per arc. Continuation lines belong to the first row."""
    rows = {}
    commands = {"ABB":"MoveC", "FANUC":"C", "KUKA":"CIRC", "YASKAWA":"MOVC"}
    if target not in commands:
        return rows
    for arc in program.actions:
        if not isinstance(arc, ArcAction):
            continue
        start,via,end = (f"<{role}:{p.name}>" for role,p in zip(
            ("起點","經過點","終點"), (arc.start_point,arc.via_point,arc.target)))
        prefix = COMMENT_PREFIXES[target]+" "
        lines = [f"圓弧 {start}，點位、姿態、工具、座標系及逼近待確認"]
        if arc.termination:
            lines.append(f"TODO_APPROXIMATION {describe(arc)}")
        reasons = [arc_note(arc)]
        if target=="FANUC":
            lines.extend([f"C P[{via}]", f"  P[{end}] <速度>mm/sec <停止方式> ;"])
        elif target=="ABB":
            lines.append(f"MoveC {via},{end},<速度>,<區域>,<工具>\\WObj:=<座標系>;")
        elif target=="KUKA":
            lines.append(f"CIRC {via},{end} <逼近>")
        else:
            reasons.append(target_note(unit))
            lines.extend(f"MOVC {point} V={target_v(arc.velocity,unit)} PL=<待確認>"
                         for point in (start,via,end))
        op = DraftOperation("circular",arc.source_line,arc.source_text,source_point=arc.target.name)
        rows[arc.source_line] = InstructionPreview(op,commands[target],tuple(reasons),
                                                   "\n".join(prefix+text for text in lines))
        for n in arc.source_lines[1:]:
            rows[n] = None
    return rows


def build_target_code_preview(program: IRProgram, target: str, *, target_v_unit=None, io_map=None,
                              reference_program=None, abb_speeddata=None) -> TargetCodePreview:
    draft = _build_draft(program, target, target_v_unit=target_v_unit, io_map=io_map,
                         abb_speeddata=abb_speeddata)
    if draft.target_brand not in {"FANUC","ABB","KUKA","YASKAWA"}:
        return draft
    comparisons = list(comparison_notes(program, reference_program)) if reference_program is not None else []
    # PR and offset motions can exist only in the specialized FANUC draft.
    standalone = not any(op.kind in {"joint","linear","circular"} for op in draft.operations)
    notes = tuple(MissingMapping("TODO_TOOL_FRAME", note, (line,))
                  for line, note in [*frame_notes(program, standalone=standalone), *comparisons])
    if not notes:
        return draft
    prefix = COMMENT_PREFIXES[draft.target_brand]
    warnings = [f"{prefix} {note}" for _,note in comparisons]
    if not draft.code and program.source_brand in {"FANUC","KUKA"}:
        warnings.extend(f"{prefix} {n.description}" for n in notes)
    code = "\n".join([*warnings, draft.code]) if warnings else draft.code
    return replace(draft, code=code, missing=draft.missing+notes)


def _build_draft(program: IRProgram, target: str, *, target_v_unit=None, io_map=None, abb_speeddata=None) -> TargetCodePreview:
    target = target.upper()
    guard_timed_waits(program, target, io_map)
    if target == "YASKAWA":
        validate_v_unit(target_v_unit)
    circles = arc_previews(program, target, target_v_unit)
    if program.source_brand == 'FANUC' and target == 'ABB' and 'fanuc_source' in program.metadata:
        from core.fanuc_abb_draft import build_fanuc_abb_draft
        return build_fanuc_abb_draft(program.metadata['fanuc_source'], program.name, io_map=io_map,
                                     circles=circles, abb_speeddata=abb_speeddata)
    if program.source_brand == 'FANUC' and target == 'KUKA' and 'fanuc_source' in program.metadata:
        from core.fanuc_kuka_draft import build_fanuc_kuka_draft
        return build_fanuc_kuka_draft(program.metadata['fanuc_source'], program.name, io_map=io_map, circles=circles)
    if program.source_brand == 'FANUC' and target == 'YASKAWA' and re.search(r'(?m)^/MN[ \t]*\r?$', program.metadata.get('fanuc_source', '')):
        from core.fanuc_yaskawa_draft import build_fanuc_yaskawa_draft
        return build_fanuc_yaskawa_draft(program, target_v_unit=target_v_unit, io_map=io_map, circles=circles)
    if program.source_brand not in SUPPORTED_SOURCES or target not in SUPPORTED_TARGETS:
        raise ValueError(f"尚未支援 {program.source_brand} → {target} 的目標程式碼預覽；不提供來源指令列表替代。")
    ops = []
    abb_speeds = {}
    comments: list[tuple[int, str]] = []
    source_prefix = COMMENT_PREFIXES[program.source_brand]
    target_prefix = COMMENT_PREFIXES[target]
    grouped: dict[tuple[str, str], list[int]] = {}

    def require(field, description, line):
        grouped.setdefault((field, description), []).append(line)

    def require_legacy_motion(line):
        missing_dat = program.source_brand == "KUKA" and "kuka_dat" not in program.metadata
        require("target_geometry", "缺少目標教點或經確認的座標轉換" + ("；來源具名點位尚缺 .DAT 資料" if missing_dat else ""), line)
        require("tool_frame", "缺少經核對的工具／座標系映射與目標姿態設定", line)
        require("speed_path", "缺少速度語意／單位對照與經確認的停點／銜接策略", line)

    if program.source_brand == "YASKAWA":
        for missing in build_yaskawa_preview(program, target).missing:
            if missing.field == "io":
                continue  # Resolve these with the per-draft table below.
            grouped[(missing.field, missing.description)] = list(missing.source_lines)
    for action in program.actions:
        line = action.source_line
        if isinstance(action, ArcAction) and line in circles:
            item = circles[line]
            ops.append(item.operation)
            for detail in item.missing:
                require("arc", detail, line)
            continue
        if program.source_brand == 'FANUC' and target == 'YASKAWA' and isinstance(action, UnsupportedOffsetAction):
            ops.append(DraftOperation('unsupported_offset', line, action.source_text))
            require('TODO_YASKAWA_OFFSET', 'TODO_YASKAWA_OFFSET：Yaskawa v1.2 未實作；偏移 PR 型別與參考座標尚未核對，保留完整來源，不產生普通運動或 Shift 指令', line)
            comments.append((line, f"' L{line} TODO_YASKAWA_OFFSET | {action.source_text.strip()}"))
            continue
        if isinstance(action, CommentAction):
            # Some parsers also use CommentAction for source-only declarations.
            # Only real source comments belong in the target draft.
            original = action.source_text.lstrip()
            if program.source_brand == 'FANUC':
                original = re.sub(r'^\d+\s*:\s*', '', original)
            if original.startswith(source_prefix):
                body = original[len(source_prefix):].strip()
                comments.append((line, f"{target_prefix} {body}" if body else target_prefix))
            continue
        if isinstance(action, RawAction):
            text = action.raw_text.strip()
            if program.source_brand == "KUKA":
                if re.fullmatch(r"(?:&ACCESS\b.*|&REL\b.*|DEF\s+\w+\s*\([^)]*\)|END)", text, re.IGNORECASE):
                    continue
                motion = re.match(r"(PTP|LIN)\s+(\S+)", text, re.IGNORECASE)
                if motion:
                    ops.append(DraftOperation("unsupported", line,
                                              action.source_text, source_point=motion[2]))
                    if "kuka_dat" in program.metadata:
                        require("source_syntax", action.warning, line)
                        continue
                    require("source_syntax", "未解析：來源 KRL 運動語法尚未完整解析；不能推定百分比、PDAT／LDAT、工具或框架", line)
                    require_legacy_motion(line)
                    continue
            if program.source_brand == "FANUC" and re.fullmatch(r"/(?:PROG\b.*|ATTR|MN|POS|END)", text):
                continue
        if isinstance(action, MoveAction):
            if action.termination and target in {"ABB", "KUKA", "FANUC", "YASKAWA"}:
                detail = describe(action)
                require("TODO_APPROXIMATION", detail, line)
                comments.append((line, f"{target_prefix} L{line} TODO_APPROXIMATION {detail}"))
            for key, value in action.source_motion_params.items():
                require("source_parameter", f"未對應來源運動參數 {key}={value}", line)
            if action.motion_type not in {MotionType.JOINT, MotionType.LINEAR} or '[RELATIVE]' in (action.comment or ''):
                ops.append(DraftOperation("unsupported", line, action.source_text))
                require("syntax", "此運動類型尚未支援完整目標語法，整條未顯示", line)
                continue
            yaskawa_v = None
            if (target=="ABB" and program.source_brand in {"KUKA","YASKAWA","FANUC"}
                    and action.motion_type==MotionType.LINEAR):
                resolved = abb_linear_speed(action.velocity, abb_speeddata)
                abb_speeds[line] = resolved
                if resolved.issue:
                    require("TODO_ABB_SPEEDDATA", resolved.issue, line)
            if target == "YASKAWA" and action.motion_type == MotionType.LINEAR:
                require("TODO_SPEED_UNIT", target_note(target_v_unit), line)
                yaskawa_v = target_v(action.velocity, target_v_unit)
            ops.append(DraftOperation("joint" if action.motion_type == MotionType.JOINT else "linear",
                                      line, action.source_text,
                                      source_point=(f"P[{action.target.name}]" if program.source_brand == "FANUC" else action.target.name),
                                      teaching_type=action.target.teaching_type, yaskawa_v=yaskawa_v))
            if target == "RUBY" and action.motion_type == MotionType.JOINT:
                require("teaching_type", f"目標教點型別／行為需確認：{action.target.teaching_type.value}；Pose 優先 MOVE_POINT（不可達時嘗試 Axis），Axis 使用 MOVE_JOINT，不宣稱跨品牌等效", line)
            if program.source_brand == "ABB":
                native = action.source_context
                facts = f"來源 {native.tool}／{native.frame}／{native.speed_text}" if native else "來源設定未完整解析"
                if "speeddata" in action.source_motion_params:
                    facts += "（來源速度待確認）"
                elif action.motion_type == MotionType.LINEAR and action.velocity is not None:
                    facts += f"（來源 v_tcp={number(action.velocity)} mm/s）"
                for field, description in (
                    ("target_geometry", "目標教點／姿態：缺少目標教點或已確認座標與姿態轉換"),
                    ("motion_settings", f"工具／座標系／速度／銜接對照：{facts}；缺少目標設定核對"),
                ):
                    require(field, description, line)
            elif program.source_brand not in {"YASKAWA"}:
                require_legacy_motion(line)
                if program.source_brand == "KUKA":
                    native = action.source_context
                    speed = native.speed_text
                    if (target in {"FANUC", "ABB", "YASKAWA"}
                            and action.motion_type == MotionType.LINEAR and action.velocity is not None):
                        speed += f"（來源線速度 {number(action.velocity)} mm/s）"
                    ref = program.metadata.get(f"kuka_ref:{line}")
                    note = f"{ref}；銜接 {native.blend or '未指定'}；缺少目標映射" if ref else "缺少 .DAT／目標映射"
                    require("source_reference", f"已解析運動 {action.target.name}；速度 {speed}；Tool[{native.tool}] Base[{native.frame}]；運動資料 {native.motion_data or 'unspecified'}；{note}", line)
            if program.source_brand == "FANUC" and action.source_context:
                native = action.source_context
                require("source_reference", f"來源 UTOOL_NUM={native.tool} UFRAME_NUM={native.frame}；速度 {native.speed_text}；停止方式 {native.blend}；/POS 教點與目標映射未核對", line)
        elif isinstance(action, WaitTimeAction):
            ops.append(DraftOperation("wait_time", line, action.source_text, duration_ms=action.duration))
        elif isinstance(action, (SetToolAction, SetBaseAction)):
            tool = isinstance(action, SetToolAction)
            ops.append(DraftOperation("set_tool" if tool else "set_frame", line, action.source_text))
            require("context_mapping", "來源工具／座標系號碼不能直接當作目標設定；缺少核對的映射", line)
        elif isinstance(action, (SetNamedDigitalOutputAction, WaitNamedDigitalInputAction, SetLogicalOutputAction, SetIOAction, WaitIOAction)):
            output = isinstance(action, (SetNamedDigitalOutputAction, SetLogicalOutputAction, SetIOAction))
            signal = action.signal if hasattr(action, "signal") else (action.source_signal or str(action.port))
            address, reason = resolve_io(io_map, program.source_brand, target, signal, output)
            ops.append(DraftOperation("set_output" if output else "wait_input", line, action.source_text,
                                      source_signal=signal, value=bool(action.value), target_signal=address))
            direction = "輸出" if output else "輸入"
            if address:
                require("io_validation", f"I/O 對照：{signal}（{direction}）→ {target} {address}；{reason}", line)
            else:
                require("io", f"I/O 對照：{signal}（{direction}）；缺少 {target} 實體訊號與工作站接線設定；{reason}", line)
        else:
            ops.append(DraftOperation("unsupported", line, action.source_text))
            require("syntax", f"此來源動作尚未支援完整目標語法，整條未顯示：{action.source_text.strip()}", line)
    missing = tuple(MissingMapping(field, description, tuple(sorted(set(source_lines))))
                    for (field, description), source_lines in grouped.items())
    instructions = []
    for op in ops:
        if op.kind == "circular":
            instructions.append(circles[op.source_line])
            continue
        reasons = tuple(item.description for item in missing if op.source_line in item.source_lines)
        speed = abb_speeds.get(op.source_line) if op.kind=="linear" else None
        code = render_draft_operation(op, target, abb_speed=speed.operand if speed else "<速度>")
        if code and speed and speed.provenance:
            code += " ! " + speed.provenance
        if code is None and not reasons:
            reasons = ("未取得完整且有效的目標指令資料",)
        instruction_kind = "axis_joint" if target == "RUBY" and op.kind == "joint" and op.teaching_type == TeachingType.AXIS else op.kind
        instructions.append(InstructionPreview(op, target_instruction(instruction_kind, target), reasons, code))
    rows = comments + [(item.operation.source_line, item.code)
                       for item in instructions if item.code is not None]
    body = [text for _, text in sorted(rows, key=lambda row: row[0])]
    if body and target in {"ABB", "KUKA"}:
        # Add the target's own program structure, never source declarations.
        name = program.name if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", program.name) else "MAIN"
        if target == "ABB":
            body = [f"MODULE {name}", "    PROC main()",
                    *(f"        {text}" for text in body), "    ENDPROC", "ENDMODULE"]
        else:
            body = [f"DEF {name}()", *(f"    {text}" for text in body), "END"]
    code = "\n".join(body)
    return TargetCodePreview(program.source_brand, target, code, tuple(ops), missing, tuple(instructions))
