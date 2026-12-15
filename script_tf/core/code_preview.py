"""Target syntax drafts and mapping reports from the same IR operations.

Draft text is not an export authorization. Missing values remain short markers.
"""
from dataclasses import dataclass
from decimal import Decimal
import re

from core.ir import (
    CommentAction, IRProgram, MotionType, MoveAction, SetIOAction,
    SetNamedDigitalOutputAction, SetLogicalOutputAction, SetToolAction, SetBaseAction,
    RawAction, TeachingType, UnsupportedOffsetAction, WaitIOAction, WaitNamedDigitalInputAction, WaitTimeAction,
)
from core.preview import MissingMapping, build_yaskawa_preview, format_source_lines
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


def render_draft_operation(op: DraftOperation, target: str) -> str | None:
    if op.kind == "wait_time":
        return render_complete_operation(op, target)
    point = f"<點:{op.source_point or '未具名'}>"
    if op.kind in {"joint", "linear"}:
        joint = op.kind == "joint"
        if target == "FANUC":
            return f"{'J' if joint else 'L'} P[{point}] <速度>{'%' if joint else 'mm/sec'} <停止方式> ;"
        if target == "ABB":
            return f"{'MoveJ' if joint else 'MoveL'} {point},<速度>,<區域>,<工具>\\WObj:=<座標系>;"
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
        signal = f"<{direction}:{op.source_signal}>"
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


def build_target_code_preview(program: IRProgram, target: str, *, target_v_unit=None) -> TargetCodePreview:
    target = target.upper()
    if target == "YASKAWA":
        validate_v_unit(target_v_unit)
    if program.source_brand == 'FANUC' and target == 'ABB' and 'fanuc_source' in program.metadata:
        from core.fanuc_abb_draft import build_fanuc_abb_draft
        return build_fanuc_abb_draft(program.metadata['fanuc_source'], program.name)
    if program.source_brand == 'FANUC' and target == 'KUKA' and 'fanuc_source' in program.metadata:
        from core.fanuc_kuka_draft import build_fanuc_kuka_draft
        return build_fanuc_kuka_draft(program.metadata['fanuc_source'], program.name)
    if program.source_brand == 'FANUC' and target == 'YASKAWA' and re.search(r'(?m)^/MN[ \t]*\r?$', program.metadata.get('fanuc_source', '')):
        from core.fanuc_yaskawa_draft import build_fanuc_yaskawa_draft
        return build_fanuc_yaskawa_draft(program, target_v_unit=target_v_unit)
    if program.source_brand not in SUPPORTED_SOURCES or target not in SUPPORTED_TARGETS:
        raise ValueError(f"尚未支援 {program.source_brand} → {target} 的目標程式碼預覽；不提供來源指令列表替代。")
    ops = []
    comments: list[tuple[int, str]] = []
    source_prefix = COMMENT_PREFIXES[program.source_brand]
    target_prefix = COMMENT_PREFIXES[target]
    grouped: dict[tuple[str, str], list[int]] = {}

    def require(field, description, line):
        grouped.setdefault((field, description), []).append(line)

    def require_legacy_motion(line):
        require("target_geometry", "缺少目標教點或經確認的座標轉換" + ("；來源具名點位尚缺 .DAT 資料" if program.source_brand == "KUKA" else ""), line)
        require("tool_frame", "缺少經核對的工具／座標系映射與目標姿態設定", line)
        require("speed_path", "缺少速度語意／單位對照與經確認的停點／銜接策略", line)

    if program.source_brand == "YASKAWA":
        for missing in build_yaskawa_preview(program, target).missing:
            grouped[(missing.field, missing.description)] = list(missing.source_lines)
    for action in program.actions:
        line = action.source_line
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
                    require("source_syntax", "未解析：來源 KRL 運動語法尚未完整解析；不能推定百分比、PDAT／LDAT、工具或框架", line)
                    require_legacy_motion(line)
                    continue
            if program.source_brand == "FANUC" and re.fullmatch(r"/(?:PROG\b.*|ATTR|MN|POS|END)", text):
                continue
        if isinstance(action, MoveAction):
            for key, value in action.source_motion_params.items():
                require("source_parameter", f"未對應來源運動參數 {key}={value}", line)
            if action.motion_type not in {MotionType.JOINT, MotionType.LINEAR} or '[RELATIVE]' in (action.comment or ''):
                ops.append(DraftOperation("unsupported", line, action.source_text))
                require("syntax", "此運動類型尚未支援完整目標語法，整條未顯示", line)
                continue
            yaskawa_v = None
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
                    require("source_reference", f"已解析運動 {action.target.name}；速度 {speed}；Tool[{native.tool}] Base[{native.frame}]；運動資料 {native.motion_data or 'unspecified'}；缺少 .DAT／目標映射", line)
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
            ops.append(DraftOperation("set_output" if output else "wait_input", line, action.source_text,
                                      source_signal=signal, value=bool(action.value)))
            direction = "輸出" if output else "輸入"
            require("io", f"I/O 對照：{signal}（{direction}）；缺少 {target} 實體訊號與工作站接線設定", line)
        else:
            ops.append(DraftOperation("unsupported", line, action.source_text))
            require("syntax", f"此來源動作尚未支援完整目標語法，整條未顯示：{action.source_text.strip()}", line)
    missing = tuple(MissingMapping(field, description, tuple(sorted(set(source_lines))))
                    for (field, description), source_lines in grouped.items())
    instructions = []
    for op in ops:
        reasons = tuple(item.description for item in missing if op.source_line in item.source_lines)
        code = render_draft_operation(op, target)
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
