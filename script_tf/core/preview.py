"""Source-only conversion preview. Never calls emitters or generates native code."""
from dataclasses import dataclass
import json
from core.ir import SetIOAction, WaitIOAction
from core.wait_timeout import guard_timed_waits
from core.arc import arc_note
from core.ir import ArcAction

from core.ir import CommentAction, IRProgram, MotionType, MoveAction, RawAction, SourceMotionContext, WaitTimeAction


def format_source_lines(lines: tuple[int, ...]) -> str:
    """Compress consecutive source lines without losing the underlying numbers."""
    groups = []
    for line in sorted(set(lines)):
        if groups and line == groups[-1][-1] + 1:
            groups[-1].append(line)
        else:
            groups.append([line])
    return "、".join(f"L{g[0]}" if len(g) == 1 else f"L{g[0]}–{g[-1]}" for g in groups)


@dataclass(frozen=True)
class PreviewStep:
    source_line: int
    source_text: str
    command: str
    point: str | None = None
    source_context: SourceMotionContext | None = None
    duration_ms: float | None = None


@dataclass(frozen=True)
class MissingMapping:
    field: str
    description: str
    source_lines: tuple[int, ...]


@dataclass(frozen=True)
class ConversionPreview:
    source_brand: str
    target_brand: str
    steps: tuple[PreviewStep, ...]
    missing: tuple[MissingMapping, ...]
    comments: tuple[tuple[int, str], ...]

    def missing_report(self) -> str:
        return "\n".join(
            f"- {item.description}；影響 {format_source_lines(item.source_lines)}"
            for item in self.missing
        )

    def report(self) -> str:
        moves = sum(step.command in {"MOVJ", "MOVL", "MOVC"} for step in self.steps)
        waits = sum(step.command == "TIMER" for step in self.steps)
        status = ("狀態：原生轉換已阻擋；此處僅為來源動作預覽，不是目標程式，不能匯出。"
                  if self.missing else "狀態：僅預覽來源動作；未執行原生轉換，不能匯出。")
        lines = [f"獨立轉換預覽：{self.source_brand} → {self.target_brand}", status,
                 f"動作順序：{moves} 個運動、{waits} 筆等待", ""]
        for step in self.steps:
            if step.command == "TIMER":
                lines.append(f"L{step.source_line} {step.source_text.strip()} → 等待 {step.duration_ms:g} ms")
            elif step.command in {"DOUT", "WAIT IN#", "MOVC"}:
                lines.append(f"L{step.source_line} {step.source_text.strip()}")
            elif step.command == "unsupported":
                lines.append(f"L{step.source_line} {step.source_text.strip()} → 未支援")
            else:
                native = step.source_context
                info = (
                    f"來源速度 {native.speed_text}；來源 {native.coordinate_system}/{native.representation}；"
                    f"TOOL {native.tool}；RCONF {native.configuration}；BLEND {native.blend or '未知（未指定）'}"
                    if native is not None else "來源運動資訊缺失，不能推定"
                )
                lines.append(f"L{step.source_line} {step.command} {step.point}；{info}")
        lines.extend(["", "缺項報告（合併同類缺項，保留全部受影響行號）", self.missing_report()])
        if self.comments:
            lines.extend(["", "來源註解（不執行，也不轉成 I/O）"])
            lines.extend(f"L{line} 註解：{text}" for line, text in self.comments)
        return "\n".join(lines)


def build_yaskawa_preview(program: IRProgram, target_brand: str) -> ConversionPreview:
    guard_timed_waits(program, target_brand)
    steps = []
    comments = []
    points = json.loads(program.metadata.get("yaskawa.points", "{}"))
    missing: dict[tuple[str, str], list[int]] = {}

    def require(field, description, line):
        missing.setdefault((field, description), []).append(line)

    for action in program.actions:
        if isinstance(action, CommentAction):
            comments.append((action.source_line, action.text))
        elif isinstance(action, (SetIOAction, WaitIOAction)):
            output = isinstance(action, SetIOAction)
            steps.append(PreviewStep(action.source_line, action.source_text, "DOUT" if output else "WAIT IN#"))
            require("io", f"I/O {action.source_signal} 缺少 {target_brand} 實體接線對照", action.source_line)
        elif isinstance(action, RawAction):
            steps.append(PreviewStep(action.source_line, action.source_text, "unsupported"))
            require("source_write", f"{action.source_text.strip()}；{action.warning}", action.source_line)
        elif isinstance(action, WaitTimeAction):
            steps.append(PreviewStep(action.source_line, action.source_text, "TIMER", duration_ms=action.duration))
        elif isinstance(action, ArcAction):
            steps.append(PreviewStep(action.source_line,action.source_text,"MOVC",action.target.name,action.source_context))
            require("arc",arc_note(action),action.source_line)
        elif isinstance(action, MoveAction):
            command = "MOVJ" if action.motion_type == MotionType.JOINT else "MOVL"
            native = action.source_context
            steps.append(PreviewStep(action.source_line, action.source_text, command,
                                     action.target.name, native))
            line = action.source_line
            require("target_geometry", f"目標教點／座標轉換：缺少 {target_brand} 目標教點或經確認的座標轉換", line)
            if native is None:
                require("source_context", "來源運動資訊：缺少原生工具、座標系、姿態與速度資訊", line)
                continue
            require("tool", f"工具映射：來源 TOOL {native.tool}；缺少 {target_brand} 工具對照與校正設定", line)
            point = points.get(action.target.name)
            if point:
                origin = f"來源點 L{point['source_line']} {point['source_text'].strip()}"
                if native.representation == "PULSE":
                    require("pulse", origin + "；脈波未校正，不推算角度或直角座標", line)
                elif len(native.configuration.split(",")) == 8:
                    require("short_rconf", origin + "；RCONF 僅 8 欄，未補齊，須核對控制器格式", line)
            require("frame", f"座標系映射：來源 {native.coordinate_system}/{native.representation}，FRAME {native.frame}，GROUP {native.group}；缺少目標座標系對照", line)
            require("configuration", f"姿態設定：來源 RCONF {native.configuration}；缺少目標姿態設定／逆解分支對照", line)
            require("blend", f"路徑銜接策略：來源 BLEND {native.blend or '未知（未指定）'}；缺少經確認的停點／過渡策略", line)
            if command == "MOVJ":
                speed_kind = "VJ 百分比"
            elif action.velocity is None or not program.metadata.get("yaskawa.v_unit"):
                speed_kind = "V 速度單位待確認"
            else:
                speed = str(action.velocity).removesuffix(".0")
                speed_kind = f"V 線速度 {program.metadata['yaskawa.v_unit']}，換算 {speed} mm/s"
            require("speed", f"速度對照：來源 {speed_kind}；缺少 {target_brand} 速度語意／單位對照", line)
    return ConversionPreview(
        program.source_brand, target_brand, tuple(steps),
        tuple(MissingMapping(field, description, tuple(sorted(set(lines))))
              for (field, description), lines in missing.items()), tuple(comments),
    )
