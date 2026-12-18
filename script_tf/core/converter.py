"""
轉換管線 (Conversion Pipeline)

負責串接 Parser → IR → Emitter 的完整流程，
並產生轉換報告。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from core.ir import (
    IRAction,
    IRProgram,
    MoveAction,
    MotionType,
    RawAction,
    SetLogicalOutputAction,
    SetNamedDigitalOutputAction,
    WaitNamedDigitalInputAction,
    SetIOAction,
    SetToolAction,
    SetBaseAction,
    WaitIOAction,
    WaitTimeAction,
    CommentAction,
    CallAction,
)
from core.registry import BrandRegistry
from core.wait_timeout import guard_timed_waits
from core.arc import arc_note
from core.ir import ArcAction
from core.preview import ConversionPreview, build_yaskawa_preview
from core.code_preview import TargetCodePreview, build_target_code_preview


class ConversionBlocked(ValueError):
    """Strict conversion failed; a separate source-only preview is available."""
    def __init__(self, preview: ConversionPreview):
        self.preview = preview
        super().__init__("Conversion blocked. No target code generated.\n" + preview.missing_report())


@dataclass
class ConversionRecord:
    """單行轉換記錄"""
    source_line: int | None
    source_text: str
    target_text: str
    ir_action_type: str
    status: str = "ok"        # "ok", "warning", "error"
    explanation: str = ""


@dataclass
class ConversionResult:
    """完整的轉換結果"""
    source_brand: str
    target_brand: str
    source_script: str
    target_script: str
    ir_program: IRProgram
    records: list[ConversionRecord] = field(default_factory=list)
    preview_reasons: list[str] = field(default_factory=list)

    @property
    def is_preview(self) -> bool:
        return bool(self.preview_reasons)

    @property
    def warnings(self) -> list[ConversionRecord]:
        return [r for r in self.records if r.status == "warning"]

    @property
    def errors(self) -> list[ConversionRecord]:
        return [r for r in self.records if r.status == "error"]

    @property
    def success(self) -> bool:
        return not self.is_preview and not self.errors

    def report(self) -> str:
        """產生人類可讀的轉換報告"""
        if self.source_brand == self.target_brand:
            return "無修改"
        comments = sum(r.ir_action_type == "CommentAction" for r in self.records)
        lines = [
            f"轉換報告：{self.source_brand} → {self.target_brand}",
            "=" * 50,
            f"總動作數：{len(self.records) - comments}",
            f"保留註解：{comments}",
            f"成功：{sum(r.status == 'ok' and r.ir_action_type != 'CommentAction' for r in self.records)}",
            f"警告：{len(self.warnings)}",
            f"錯誤：{len(self.errors)}",
            "=" * 50,
            "",
        ]
        if self.is_preview:
            lines.extend(["狀態：預覽，不能部署", *self.preview_reasons, ""])
        for rec in self.records:
            status_icon = {"ok": "[OK]", "warning": "[WARN]", "error": "[ERR]"}
            icon = status_icon.get(rec.status, "[ ? ]")
            lines.append(f"{icon} 第 {rec.source_line} 行: {rec.source_text.strip()}")
            lines.append(f"     → {rec.target_text.strip()}")
            if rec.explanation:
                lines.append(f"     說明: {rec.explanation}")
            lines.append("")
        return "\n".join(lines)


class Converter:
    """轉換引擎：串接 Parser → IR → Emitter"""

    def __init__(self, registry: BrandRegistry) -> None:
        self.registry = registry

    def preview(self, script: str, source_brand: str, target_brand: str,
                program_name: str = "MAIN", *, source_v_unit=None) -> ConversionPreview:
        if source_brand.upper() != "YASKAWA":
            raise ValueError("Source-only preview currently supports YASKAWA input")
        source = self.registry.get(source_brand)
        target = self.registry.get(target_brand)
        if source is None or target is None:
            raise ValueError("Unknown source or target brand")
        program = source.parser.parse(script, program_name, source_v_unit=source_v_unit)
        return build_yaskawa_preview(program, target.name)

    def code_preview(self, script: str, source_brand: str, target_brand: str,
                     program_name: str = "MAIN", *, source_v_unit=None, target_v_unit=None, dat_text=None, io_map=None,
                     reference_program: IRProgram | None = None, abb_speeddata=None) -> TargetCodePreview:
        source, target = self.registry.get(source_brand), self.registry.get(target_brand)
        if source is None or target is None:
            raise ValueError("尚未支援的來源或目標品牌")
        if source.name == target.name:
            return TargetCodePreview(source.name, target.name, script, (), (), (), unchanged=True)
        options = {"source_v_unit": source_v_unit} if source.name == "YASKAWA" else {}
        if source.name == "KUKA" and dat_text is not None:
            options["dat_text"] = dat_text
        program = source.parser.parse(script, program_name, **options)
        return build_target_code_preview(program, target.name, target_v_unit=target_v_unit,
                                         io_map=io_map, reference_program=reference_program,
                                         abb_speeddata=abb_speeddata)

    def convert(
        self,
        script: str,
        source_brand: str,
        target_brand: str,
        program_name: str = "MAIN",
        *, source_v_unit=None, dat_text=None, abb_speeddata=None,
    ) -> ConversionResult:
        """執行完整的轉換流程"""
        # 取得品牌
        src = self.registry.get(source_brand)
        tgt = self.registry.get(target_brand)
        if src is None:
            raise ValueError(f"未知的來源品牌: {source_brand}")
        if tgt is None:
            raise ValueError(f"未知的目標品牌: {target_brand}")
        if src.name == tgt.name:
            return ConversionResult(src.name, tgt.name, script, script, IRProgram(name=program_name, source_brand=src.name), [])
        if tgt.emitter is None:
            raise ValueError(f"{target_brand.upper()} is input-only; output is not supported")

        # Step 1: Parse → IR
        options = {"source_v_unit": source_v_unit} if src.name == "YASKAWA" else {}
        if src.name == "KUKA" and dat_text is not None:
            options["dat_text"] = dat_text
        ir_program = src.parser.parse(script, program_name, **options)
        ir_program.source_brand = source_brand.upper()
        guard_timed_waits(ir_program, tgt.name)
        arcs = [arc_note(a) for a in ir_program.actions if isinstance(a, ArcAction)]
        if arcs:
            raise ValueError("Conversion blocked. No target code generated.\n" + "\n".join(arcs))

        # Native source metadata is not a list of target parameters to allow.
        # Even a complete source pose needs reviewed target mappings before emit.
        if src.name == "YASKAWA" and any(isinstance(a, MoveAction) for a in ir_program.actions):
            raise ConversionBlocked(build_yaskawa_preview(ir_program, tgt.name))

        # Step 2: 單位轉換

        blockers = []
        for action in ir_program.actions:
            if (src.name in {"ABB", "KUKA", "FANUC", "YASKAWA"}
                    and tgt.name in {"ABB", "KUKA", "FANUC", "YASKAWA"}
                    and isinstance(action, (SetIOAction, WaitIOAction))):
                unsupported = f"YASKAWA output does not support {type(action).__name__}. " if tgt.name == "YASKAWA" else ""
                blockers.append(f"L{action.source_line} {action.source_text}；{unsupported}"
                                f"缺少 {src.name} → {tgt.name} 正式 I/O 對照與工作站接線核對")
            if src.name == "KUKA" and isinstance(action, RawAction):
                issue = ir_program.metadata.get(f"kuka_error:{action.source_line}")
                if issue:
                    blockers.append(f"L{action.source_line} {action.source_text}；{issue}")
            if isinstance(action, (SetNamedDigitalOutputAction, WaitNamedDigitalInputAction)):
                direction = "輸出" if isinstance(action, SetNamedDigitalOutputAction) else "輸入"
                blockers.append(
                    f"L{action.source_line} Unmapped named digital I/O: "
                    f"{action.signal}（{direction}）={int(action.value)}; "
                    f"缺少 {source_brand.upper()} → {target_brand.upper()} "
                    "明確的目標 I/O 對照與工作站接線設定。"
                )
            if isinstance(action, SetLogicalOutputAction):
                blockers.append(
                    f"L{action.source_line} Unmapped iRUBY logical outputs: {action.signal}"
                )
            if isinstance(action, MoveAction):
                if src.name == "KUKA":
                    reference = ir_program.metadata.get(f"kuka_ref:{action.source_line}")
                    point_info = (f"{reference}；{action.source_context.speed_text}；缺少"
                                  if reference else "缺少 .DAT 教點、")
                    blockers.append(f"L{action.source_line} 已解析 KUKA 運動 {action.target.name}；{point_info}目標教點／映射、工具／座標系、姿態、速度與過渡策略。")
                if action.source_context is not None and action.source_context.brand == "ABB":
                    blockers.append(f"L{action.source_line} ABB motion requires explicit target teaching, tool/frame, configuration, speed and path mappings")
                for key, value in action.source_motion_params.items():
                    blockers.append(
                        f"L{action.source_line} Unmapped source motion parameters: {key}={value}"
                    )
        if blockers:
            raise ValueError("Conversion blocked. No target code generated.\n" + "\n".join(blockers))

        slot_selection = any(isinstance(a, (SetToolAction,SetBaseAction)) for a in ir_program.actions)
        fanuc_motion = src.name=="FANUC" and (
            any(isinstance(a, MoveAction) for a in ir_program.actions)
            or any(e.kind in {"write","unknown"} for e in ir_program.frame_events))
        if (src.name in {"FANUC","KUKA"} and tgt.name in {"FANUC","ABB","KUKA","YASKAWA"}
                and (slot_selection or fanuc_motion)):
            # Native emitters require a resolved target termination. Keep source
            # intent in the same review-only draft used by code_preview.
            draft = build_target_code_preview(ir_program, tgt.name, abb_speeddata=abb_speeddata)
            records = [ConversionRecord(i.operation.source_line, i.operation.source_text,
                                        i.code or "", i.operation.kind,
                                        "warning" if i.missing or not i.code else "ok",
                                        "；".join((i.status, *i.missing)))
                       for i in draft.instructions]
            reasons = ["工具／工作座標待映射，不能正式匯出"]
            reasons.extend(m.description for m in draft.missing if m.field=="TODO_TOOL_FRAME")
            if any(isinstance(a, MoveAction) for a in ir_program.actions):
                reasons.append("停止／逼近策略待映射，不能正式匯出")
            return ConversionResult(src.name, tgt.name, script, draft.code, ir_program, records, reasons)

        self._convert_units(ir_program, src.definition, tgt.definition)

        # Step 3: IR → Emit
        target_script = tgt.emitter.emit(ir_program)

        # Unresolved KRL motions must remain previews even with a paired DAT.
        preview_reasons = []
        if src.name == "KUKA" and tgt.name == "FANUC":
            for action in ir_program.actions:
                is_motion = isinstance(action, MoveAction) or (
                    isinstance(action, RawAction)
                    and action.raw_text.upper().split(maxsplit=1)[0] in {"PTP", "LIN", "CIRC"}
                )
                if is_motion:
                    if "kuka_dat" in ir_program.metadata and isinstance(action, RawAction):
                        preview_reasons.append(f"L{action.source_line} {action.warning}")
                        continue
                    preview_reasons.append(
                        f"L{action.source_line} 缺少 .DAT 點位解析與 FANUC 目標教點；"
                        "目的點、工具、座標系和過渡尚未完整解析或核對。"
                    )
            if preview_reasons:
                target_script = "! PREVIEW ONLY - NOT DEPLOYABLE\n" + target_script

        # Step 4: 建立轉換記錄
        target_lines = target_script.splitlines()
        if preview_reasons:
            target_lines = target_lines[1:]  # The preview banner is not an action.
        records = self._build_records(ir_program, target_lines, src, tgt)
        # An emitter can preserve unconverted actions as diagnostic comments.
        # Keep the reviewable output and the pre-emission blockers distinct.
        incomplete = [f"L{r.source_line}" for r in records if r.status == "warning"]
        if incomplete:
            preview_reasons.append("未轉出動作，請核對逐行警告：" + "、".join(incomplete))

        return ConversionResult(
            source_brand=source_brand.upper(),
            target_brand=target_brand.upper(),
            source_script=script,
            target_script=target_script,
            ir_program=ir_program,
            records=records,
            preview_reasons=preview_reasons,
        )

    def _convert_units(
        self, program: IRProgram, src_def: dict, tgt_def: dict
    ) -> None:
        """處理不同品牌之間的單位轉換"""
        src_conv = src_def.get("unit_conversion", {})
        tgt_conv = tgt_def.get("unit_conversion", {})

        for action in program.actions:
            if isinstance(action, MoveAction) and action.velocity is not None:
                # 先轉為 IR 標準單位 (mm/s)
                if "velocity_linear" in src_conv:
                    action.velocity *= src_conv["velocity_linear"].get("to_ir", 1)
                # 再從 IR 轉為目標單位
                if "velocity_linear" in tgt_conv:
                    action.velocity *= tgt_conv["velocity_linear"].get("from_ir", 1)

    def _build_records(
        self, ir_program: IRProgram, target_lines: list[str], src, tgt
    ) -> list[ConversionRecord]:
        """建立轉換記錄（逐行對照）"""
        records = []
        # 跳過 header 行數
        header_lines = (
            target_lines.index("NOP") + 1 if tgt.name == "YASKAWA"
            else len(tgt.definition.get("file_header", "").splitlines())
        )

        footer = tgt.definition.get("file_footer", "").splitlines()
        body_end = len(target_lines) - len(footer) if footer and target_lines[-len(footer):] == footer else len(target_lines)
        comment_prefix = tgt.definition.get("comment_prefix", "'")
        for i, action in enumerate(ir_program.actions):
            target_idx = i + header_lines
            target_text = (
                target_lines[target_idx] if target_idx < body_end else ""
            )

            rec = ConversionRecord(
                source_line=action.source_line,
                source_text=action.source_text or "",
                target_text=target_text,
                ir_action_type=type(action).__name__,
                explanation=self._explain(action, src.name, tgt.name),
            )

            if isinstance(action, RawAction):
                rec.status = "warning"
                rec.explanation = action.warning
            elif isinstance(action, (MoveAction, WaitTimeAction, SetIOAction, WaitIOAction)) and (
                not target_text.strip() or target_text.lstrip().startswith(comment_prefix)
            ):
                rec.status = "warning"
                rec.explanation += "；未產生有效目標指令"

            records.append(rec)
        return records

    @staticmethod
    def _explain(action: IRAction, src_name: str, tgt_name: str) -> str:
        """為每個轉換動作產生簡要說明"""
        if isinstance(action, MoveAction):
            motion_names = {
                MotionType.JOINT: "關節運動",
                MotionType.LINEAR: "直線運動",
                MotionType.CIRCULAR: "圓弧運動",
            }
            name = motion_names.get(action.motion_type, "移動")
            parts = [name]
            if action.velocity is not None:
                parts.append(f"速度={action.velocity}")
            if action.velocity_percent is not None:
                parts.append(f"速度={action.velocity_percent}%")
            if action.target.name:
                parts.append(f"目標={action.target.name}")
            return "、".join(parts)

        if isinstance(action, SetIOAction):
            return f"設定 DO[{action.port}] = {'ON' if action.value else 'OFF'}"

        if isinstance(action, WaitIOAction):
            return f"等待 DI[{action.port}] = {'ON' if action.value else 'OFF'}"

        if isinstance(action, WaitTimeAction):
            return f"等待 {action.duration}ms"

        if isinstance(action, CommentAction):
            return "註解"

        if isinstance(action, CallAction):
            return f"呼叫子程式: {action.program_name}"

        if isinstance(action, RawAction):
            return action.warning

        return ""
