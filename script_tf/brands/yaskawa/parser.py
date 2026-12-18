"""Strict input-only YRC1000 INFORM subset. No pulse-to-angle conversion."""
from __future__ import annotations

import json
import math
import re

from core.ir import (BlendMode, CartesianPose, CommentAction, IRProgram, MotionType,
                     MoveAction, Position, RawAction, SourceMotionContext, TeachingType, WaitTimeAction)
from core.parser_base import BrandParser
from core.ir import SetIOAction, WaitIOAction
from core.wait_timeout import yaskawa_wait
from core.termination import annotate
from brands.yaskawa.frames import collect as collect_frames
from brands.yaskawa.arc import parse_group
from core.yaskawa_speed import source_mm_s, validate_v_unit

NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"


class YaskawaParser(BrandParser):
    def can_parse(self, script: str) -> bool:
        return re.match(r"/JOB(?:\s*$|\s*\r?\n)", script.lstrip("\ufeff \t\r\n")) is not None

    def parse(self, script: str, program_name: str = "", *, source_v_unit=None) -> IRProgram:
        validate_v_unit(source_v_unit)
        program = IRProgram(name=program_name, source_brand="YASKAWA")
        if source_v_unit is not None:
            program.metadata["yaskawa.v_unit"] = source_v_unit
        section = "start"
        headers = {}
        context = {}
        context_lines = {}
        point_info = {}
        instructions = []
        count = None
        ended = False

        def fail(line, message):
            raise ValueError(f"YASKAWA line {line}: {message}")

        def numbers(value, line, size, integer=False):
            parts = [p.strip() for p in value.split(",")]
            pattern = r"[+-]?\d+" if integer else NUMBER
            if len(parts) != size or any(not re.fullmatch(pattern, p) for p in parts):
                fail(line, f"expected {size} {'integer' if integer else 'numeric'} fields")
            result = [int(p) if integer else float(p) for p in parts]
            if any(not math.isfinite(p) for p in result):
                fail(line, "non-finite numeric value")
            return result

        lines = script.lstrip("\ufeff").splitlines()
        for line_no, raw in enumerate(lines, 1):
            text = raw.strip()
            if not text:
                continue
            if text == "/JOB" and section == "start":
                section = "job"
                continue
            if text.startswith("//NAME ") and section == "job" and "NAME" not in headers:
                program.name = text[7:].strip()
                headers["NAME"] = line_no
                continue
            if text == "//POS" and section == "job":
                section = "pos"
                continue
            if text == "//INST" and section == "pos":
                section = "inst"
                continue
            if text.startswith("///"):
                key, _, value = text[3:].partition(" ")
                value = value.strip()
                if section == "pos":
                    if key == "NPOS" and count is None:
                        counts = numbers(value, line_no, 6, True)
                        if counts[0] < 0 or any(counts[1:]):
                            fail(line_no, "only C teaching points are supported; no external axes or variables")
                        count = (counts[0], line_no)
                    elif key == "TOOL" and re.fullmatch(r"\d+", value) and 0 <= int(value) <= 63:
                        context["tool"] = value
                        context_lines["tool"] = line_no
                    elif key == "POSTYPE" and value in {"BASE", "PULSE"}:
                        # HW1483390 §4.1.3: TOOL is independent of the data
                        # representation. Never carry Cartesian RCONF into PULSE.
                        for field in ("format", "rconf"):
                            context.pop(field, None)
                            context_lines.pop(field, None)
                        context["postype"] = value
                        context_lines["postype"] = line_no
                    elif key in {"RECTAN", "PULSE"} and not value:
                        if key == "RECTAN" and context.get("postype") == "PULSE":
                            fail(context_lines["postype"], f"POSTYPE PULSE conflicts with RECTAN at L{line_no}")
                        if key == "PULSE" and context.get("postype") != "PULSE":
                            fail(line_no, "PULSE requires POSTYPE PULSE")
                        context["format"] = key
                        context_lines["format"] = line_no
                    elif key == "RCONF":
                        if context.get("postype") == "PULSE":
                            fail(line_no, "RCONF cannot describe pulse data")
                        # GP12 offline exports use eight fields. Do not expand
                        # this compatibility form into the manual's 24 fields.
                        numbers(value, line_no, 8 if value.count(",") == 7 else 24, True)
                        context["rconf"] = value
                        context_lines["rconf"] = line_no
                    else:
                        fail(line_no, f"unsupported position header: {text}")
                    continue
                if section == "inst" and not instructions:
                    if key in headers:
                        fail(line_no, f"duplicate header {key}")
                    if key == "GROUP1" and value == "RB1":
                        pass
                    elif key == "FRAME" and value == "BASE":
                        pass
                    elif key == "DATE" and value:
                        pass
                    elif key == "COMM" and 0 < len(value) <= 32:
                        pass
                    elif key == "ATTR" and value.replace(" ", "") in {"SC,RW", "SC,RW,RJ"}:
                        pass
                    else:
                        fail(line_no, f"unsupported instruction header: {text}")
                    headers[key] = line_no
                    program.metadata[f"yaskawa.{key.lower()}"] = value
                    continue
                fail(line_no, f"unexpected header: {text}")
            if section == "pos":
                match = re.fullmatch(r"(C\d{5})\s*=\s*(.+)", text)
                if not match:
                    fail(line_no, "only six-component Cxxxxx points are supported")
                name, value = match.groups()
                if int(name[1:]) > 9997:
                    fail(line_no, "C point index exceeds 09997")
                if name in program.positions:
                    fail(line_no, f"duplicate point {name}")
                pulse = context.get("postype") == "PULSE"
                if pulse:
                    if "tool" not in context or context.get("format") != "PULSE":
                        fail(line_no, "point requires TOOL, POSTYPE PULSE and PULSE")
                elif set(context) != {"tool", "postype", "format", "rconf"}:
                    fail(line_no, "point requires TOOL, POSTYPE BASE, RECTAN and RCONF")
                values = numbers(value, line_no, 6, integer=pulse)
                # JointPose is in degrees. Pulse counts must never populate it.
                program.positions[name] = Position(name=name) if pulse else Position(
                    name=name, cartesian=CartesianPose(*values), teaching_type=TeachingType.POSE)
                point_info[name] = dict(context, rconf=context.get("rconf"), values=values,
                                        header_lines=context_lines.copy(), source_line=line_no, source_text=raw)
                continue
            if section == "inst":
                if ended:
                    fail(line_no, "content after END")
                instructions.append((line_no, raw, text))
                ended = text == "END"
                continue
            fail(line_no, f"unexpected content: {text}")

        eof = len(lines) + 1
        if section != "inst" or "NAME" not in headers:
            fail(eof, "missing /JOB, //NAME, //POS or //INST")
        if count is None:
            fail(eof, "missing NPOS")
        if count[0] != len(program.positions):
            fail(count[1], "NPOS does not match declared points")
        if "GROUP1" not in headers:
            fail(eof, "requires GROUP1 RB1")
        frame = program.metadata.get("yaskawa.frame")
        relative = program.metadata.get("yaskawa.attr", "").replace(" ", "") == "SC,RW,RJ"
        pulse_only = bool(point_info) and all(p["format"] == "PULSE" for p in point_info.values())
        if frame is None and not (relative or pulse_only):
            fail(eof, "requires FRAME BASE")
        for point in point_info.values():
            point["frame"] = frame
            if frame is not None:
                point["header_lines"]["frame"] = headers["FRAME"]
        if not instructions or instructions[0][2] != "NOP" or not ended:
            fail(eof, "requires initial NOP and final END")

        consumed = 0
        for index, (line_no, raw, text) in enumerate(instructions):
            if index < consumed:
                continue
            if re.match(r"MOVC\b", text):
                program.add(parse_group(instructions,index,program,point_info,source_v_unit))
                consumed = index+3
                continue
            source = dict(source_line=line_no, source_text=raw)
            if text in {"NOP", "END"}:
                continue
            if text.startswith("'"):
                program.add(CommentAction(text=text[1:], **source))
                continue
            if re.match(r"WAIT\s+IN#", text) and re.search(r"\sT\s*=", text):
                following = next((n for n, _, cmd in instructions[index+1:] if not cmd.startswith("'")), None)
                program.add(yaskawa_wait(text, line_no, raw, following))
                continue
            output = text.startswith("DOUT")
            pattern = (r"DOUT\s+OT#\(([1-9]\d*)\)\s+(ON|OFF)" if output else
                       r"WAIT\s+IN#\(([1-9]\d*)\)\s*=\s*(ON|OFF)")
            io = re.fullmatch(pattern, text)
            if io:
                cls = SetIOAction if output else WaitIOAction
                signal = "OT" if output else "IN"
                program.add(cls(port=int(io[1]), source_signal=f"{signal}#({io[1]})",
                                value=io[2]=="ON", **source))
                continue
            # Recognize only the observed forms, retaining all writes as
            # unsupported operations. Do not evaluate position variables.
            if re.fullmatch(r"SETE\s+P\d{5}\s+\([1-6]\)\s+[+-]?\d+", text):
                program.add(RawAction(raw_text=text, warning="SETE 位置變數寫入待核對，未推算校正值", **source))
                continue
            write = re.fullmatch(r"SETTOOL\s+TL#\((\d+)\)\s+(P\d{5})", text)
            if write:
                program.add(RawAction(raw_text=text, warning=(
                    f"SETTOOL 工具槽位 {write[1]} 寫入 {write[2]}，選配與校正待確認，未套用"), **source))
                continue
            match = re.fullmatch(rf"(MOVJ|MOVL)\s+(C\d{{5}})\s+(VJ|V)=({NUMBER})(?:\s+(PL=[0-8]))?", text)
            if match:
                command, name, speed_kind, speed_text, blend = match.groups()
                if name not in program.positions:
                    fail(line_no, f"missing point {name}")
                speed = float(speed_text)
                if not math.isfinite(speed) or speed <= 0:
                    fail(line_no, "speed must be finite and positive")
                if speed_kind != ("VJ" if command == "MOVJ" else "V") or (speed_kind == "VJ" and speed > 100):
                    fail(line_no, "MOVJ requires VJ percent (0,100]; MOVL requires V")
                native = point_info[name]
                source_context = SourceMotionContext(
                    brand="YASKAWA", coordinate_system=native["postype"],
                    representation=native["format"], tool=native["tool"],
                    configuration=native["rconf"] or "不適用（PULSE）", group=program.metadata["yaskawa.group1"],
                    frame=frame or "未指定",
                    speed_text=f"{speed_kind}={speed_text}", blend=blend,
                )
                program.add(MoveAction(target=program.positions[name],
                    motion_type=MotionType.JOINT if command == "MOVJ" else MotionType.LINEAR,
                    velocity_percent=speed if command == "MOVJ" else None,
                    velocity=source_mm_s(speed, source_v_unit) if command == "MOVL" else None,
                    blend_mode=BlendMode.UNKNOWN, source_context=source_context, **source))
                continue
            match = re.fullmatch(rf"TIMER\s+T=({NUMBER})", text)
            if match:
                duration = float(match[1]) * 1000
                if not math.isfinite(duration) or duration < 0:
                    fail(line_no, "TIMER must be finite and nonnegative")
                program.add(WaitTimeAction(duration=duration, **source))
                continue
            fail(line_no, f"unsupported instruction or modifier: {text}")
        program.metadata["yaskawa.points"] = json.dumps(point_info, ensure_ascii=False)
        program.metadata["yaskawa.source"] = script
        annotate(program, script, "YASKAWA")
        collect_frames(program, script, point_info)
        return program
