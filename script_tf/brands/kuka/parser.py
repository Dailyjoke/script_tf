"""KRL named PTP/LIN input. Native metadata is never a target mapping.

Only explicitly supplied DAT text participates in name resolution.
"""
from decimal import Decimal
from pathlib import Path
import re

import yaml

from core.ir import BlendMode, MotionType, MoveAction, Position, RawAction, SourceMotionContext
from core.parser_base import GenericParser as _GenericBase
from brands.kuka.dat import resolve_pair
from brands.kuka.arc import resolve_circles
from core.ir import SetIOAction, WaitIOAction
from core.wait_timeout import kuka_wait, resolve_kuka
from core.termination import annotate
from brands.kuka.frames import collect as collect_frames


class KUKAParser(_GenericBase):
    def __init__(self):
        super().__init__(yaml.safe_load(Path(__file__).with_name("definition.yaml").read_text(encoding="utf-8")))

    def parse(self, script, program_name="", *, dat_text=None):
        program = super().parse(script, program_name)
        resolve_kuka(program, script)
        if dat_text is not None:
            resolve_pair(program, script, dat_text)
        if re.search(r"(?im)^\s*CIRC\b",script):
            resolve_circles(program)
        annotate(program, script, "KUKA")
        collect_frames(program, script)
        return program

    def _try_match(self, stripped, line_num, raw_line):
        code = stripped.split(";", 1)[0].strip()
        if re.match(r"(?:WAIT\s+FOR\b|\$OUT\s*\[)", code, re.I):
            source = dict(source_line=line_num, source_text=raw_line)
            if re.search(r"\$TIMER_FLAG\s*\[", code, re.I):
                return kuka_wait(code, line_num, raw_line)
            output = code.startswith("$")
            if output:
                match = re.fullmatch(r"\$OUT\[(\d+)\]\s*=\s*(TRUE|FALSE)", code, re.I)
            else:
                condition = re.sub(r"^WAIT\s+FOR\s+", "", code, flags=re.I)
                if condition.startswith("(") and condition.endswith(")"):
                    condition = condition[1:-1].strip()
                match = re.fullmatch(r"\$IN\[(\d+)\]\s*==\s*(TRUE|FALSE)", condition, re.I)
            if not match:
                return RawAction(raw_text=raw_line, warning="不支援複合 I/O 條件", **source)
            cls = SetIOAction if output else WaitIOAction
            signal = "$OUT" if output else "$IN"
            return cls(port=int(match[1]), source_signal=f"{signal}[{match[1]}]",
                       value=match[2].upper()=="TRUE", **source)
        if not re.match(r"(?:PTP|LIN)\b", code, re.IGNORECASE):
            return super()._try_match(stripped, line_num, raw_line)
        match = re.fullmatch(
            r"(PTP|LIN)\s+([A-Za-z_]\w*)\s+"
            r"(Vel\s*=\s*([+]?(?:\d+(?:\.\d*)?|\.\d+))\s*(%|m/s))"
            r"(?:\s+(.*))?", code, re.IGNORECASE,
        )
        source = dict(source_line=line_num, source_text=raw_line)
        if not match:
            if re.match(r"PTP\s+\$AXIS_ACT\b", code, re.I):
                return RawAction(raw_text=raw_line, warning="$AXIS_ACT 為當前軸設定位置，非固定教點", **source)
            if re.fullmatch(r"(PTP|LIN)\s+\w+(?:\s+C_(?:PTP|DIS))?", code, re.I):
                return RawAction(raw_text=raw_line, warning="缺少來源 .DAT，無法核對具名教點及運動資料", **source)
            return RawAction(raw_text=raw_line, **source)
        command, point, speed_text, speed, unit, tail = match.groups()
        joint = command.upper() == "PTP"
        if (joint and unit != "%") or (not joint and unit.lower() != "m/s"):
            return RawAction(raw_text=raw_line, **source)
        tool = base = "unspecified"
        data = blend = None
        # Unknown or duplicate modifiers keep the whole line unparsed.
        seen = set()
        for token in (tail or "").split():
            setting = re.fullmatch(r"(Tool|Base)\[(\d+)\]", token, re.IGNORECASE)
            if setting:
                key, value = setting.groups()
                key = key.upper()
                if key == "TOOL":
                    tool = value
                else:
                    base = value
            elif re.fullmatch(r"(?:PDAT\w*|LDAT\w*|DEFAULT)", token, re.IGNORECASE):
                key, data = "DATA", token
            elif token.upper() in {"C_PTP", "C_DIS", "C_VEL", "C_ORI"}:
                key, blend = "BLEND", token
            else:
                return RawAction(raw_text=raw_line, **source)
            if key in seen:
                return RawAction(raw_text=raw_line, **source)
            seen.add(key)
        return MoveAction(
            motion_type=MotionType.JOINT if joint else MotionType.LINEAR,
            target=Position(name=point),
            velocity_percent=float(speed) if joint else None,
            # KRL LIN uses m/s. Normalize before preview or strict conversion.
            velocity=None if joint else float(Decimal(speed) * 1000),
            blend_mode=BlendMode.CONTINUOUS if blend else BlendMode.UNKNOWN,
            source_context=SourceMotionContext(
                brand="KUKA", coordinate_system=base, representation="named DAT reference",
                tool=tool, configuration="unresolved", group="unspecified", frame=base,
                speed_text=speed_text, blend=blend, motion_data=data,
            ), **source,
        )
