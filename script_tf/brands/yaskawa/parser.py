"""Strict input-only YRC1000 INFORM subset. No pulse-to-angle conversion."""
from __future__ import annotations

import json
import math
import re

from core.ir import BlendMode, CartesianPose, CommentAction, IRProgram, MotionType, MoveAction, Position, SourceMotionContext, WaitTimeAction
from core.parser_base import BrandParser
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
                    elif key == "POSTYPE" and value == "BASE":
                        context["postype"] = value
                    elif key == "RECTAN" and not value:
                        context["format"] = "RECTAN"
                    elif key == "RCONF":
                        numbers(value, line_no, 24, True)
                        context["rconf"] = value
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
                    elif key == "ATTR" and value.replace(" ", "") == "SC,RW":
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
                    fail(line_no, "only six-component Cxxxxx Cartesian points are supported")
                name, value = match.groups()
                if int(name[1:]) > 9997:
                    fail(line_no, "C point index exceeds 09997")
                if name in program.positions:
                    fail(line_no, f"duplicate point {name}")
                if set(context) != {"tool", "postype", "format", "rconf"}:
                    fail(line_no, "point requires TOOL, POSTYPE BASE, RECTAN and RCONF")
                pose = numbers(value, line_no, 6)
                program.positions[name] = Position(name=name, cartesian=CartesianPose(*pose))
                point_info[name] = dict(context, source_line=line_no, source_text=raw)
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
        if "GROUP1" not in headers or "FRAME" not in headers:
            fail(eof, "requires GROUP1 RB1 and FRAME BASE")
        if not instructions or instructions[0][2] != "NOP" or not ended:
            fail(eof, "requires initial NOP and final END")

        for line_no, raw, text in instructions:
            source = dict(source_line=line_no, source_text=raw)
            if text in {"NOP", "END"}:
                continue
            if text.startswith("'"):
                program.add(CommentAction(text=text[1:], **source))
                continue
            match = re.fullmatch(rf"(MOVJ|MOVL)\s+(C\d{{5}})\s+(VJ|V)=({NUMBER})", text)
            if match:
                command, name, speed_kind, speed_text = match.groups()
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
                    configuration=native["rconf"], group=program.metadata["yaskawa.group1"],
                    frame=program.metadata["yaskawa.frame"],
                    speed_text=f"{speed_kind}={speed_text}", blend=None,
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
        return program
