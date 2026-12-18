"""ABB digital I/O and symbolic motion subset; unknown syntax remains explicit."""
import math
from pathlib import Path
import re

import yaml

from core.ir import (
    BlendMode, CommentAction, MotionType, MoveAction, Position, SourceMotionContext, TeachingType, WaitTimeAction,
    CallAction, RawAction, SetIOAction, SetNamedDigitalOutputAction,
    WaitIOAction, WaitNamedDigitalInputAction,
)
from core.parser_base import GenericParser
from core.wait_timeout import abb_wait, resolve_abb
from core.termination import annotate
from brands.abb.frames import collect as collect_frames
from brands.abb.arc import parse_movec, resolve_starts


# RW 6.16.04, 3HAC050917-001 AC §3.75. vmax depends on the robot.
_PREDEFINED = {f"v{n}": float(n) for n in (
    5, 10, 20, 30, 40, 50, 60, 80, 100, 150, 200, 300, 400, 500, 600, 800,
    1000, 1500, 2000, 2500, 3000, 4000, 5000, 6000, 7000,
)}
# RW6 Overview p. 15, plus configuration instructions and TASK storage.
_NON_CALLS = frozenset("""
    ALIAS AND BACKWARD CASE CONNECT CONST DEFAULT DIV DO ELSE ELSEIF ENDFOR
    ENDFUNC ENDIF ENDMODULE ENDPROC ENDRECORD ENDTEST ENDTRAP ENDWHILE ERROR
    EXIT FALSE FOR FROM FUNC GOTO IF INOUT LOCAL MOD MODULE NOSTEPIN NOT NOVIEW
    OR PERS PROC RAISE READONLY RECORD RETRY RETURN STEP SYSMODULE TEST THEN
    TO TRAP TRUE TRYNEXT UNDO VAR VIEWONLY WHILE WITH XOR CONFJ CONFL TASK
""".split())
_SPEED_DECL = re.compile(
    r"(?:(?:LOCAL|TASK)\s+)?(CONST|VAR|PERS)\s+speeddata\s+([A-Za-z_]\w*)\b(.*)", re.I)
_NUM = r"[+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?"
_AGGREGATE = r"\[[^\[\];]*\]"
_LITERAL = re.compile(r"\[\s*" + r"\s*,\s*".join([f"({_NUM})"] * 4) + r"\s*\]")


def _literal_tcp(text):
    # RW6 §3.75: validate the entire record before using its first component.
    if literal := _LITERAL.fullmatch(text):
        values = list(map(float, literal.groups()))
        if all(math.isfinite(v) for v in values) and values[0] > 0:
            return values[0]
    return None


def _resolve_speeds(program):
    """Resolve literal constants within this parse only, respecting routine scope."""
    module = {}
    local = None
    moves = []
    for index, action in enumerate(program.actions):
        code = action.source_text.partition("!")[0].strip()
        if re.match(r"(?:MODULE|ENDMODULE)\b", code, re.I):
            module, local = {}, None
        elif re.match(r"(?:LOCAL\s+)?(?:PROC|FUNC|TRAP)\b", code, re.I):
            local = {}
        elif re.match(r"END(?:PROC|FUNC|TRAP)\b", code, re.I):
            local = None
        elif decl := _SPEED_DECL.fullmatch(code):
            scope = module if local is None else local
            name = decl[2].lower()
            value = None
            literal = re.fullmatch(rf"\s*:=\s*({_AGGREGATE})\s*;", decl[3])
            if name not in scope and decl[1].upper() == "CONST" and literal:
                value = _literal_tcp(literal[1])
            # A duplicate or dynamic declaration must not fall back to a preset.
            scope[name] = (value, index)
        elif isinstance(action, MoveAction):
            moves.append((action, module, local))

    for move, module, local in moves:
        name = move.source_context.speed_text.lower()
        if name.startswith("["):
            tcp, index = _literal_tcp(name), None
        else:
            scope = local if local is not None and name in local else module
            tcp, index = scope.get(name, (_PREDEFINED.get(name), None))
        if tcp is None:
            move.source_motion_params["speeddata"] = move.source_context.speed_text
            continue
        if move.motion_type in (MotionType.LINEAR, MotionType.CIRCULAR):
            move.velocity = tcp
        if index is not None:
            # Only consume a declaration referenced by a blocked ABB motion.
            decl = program.actions[index]
            program.actions[index] = CommentAction(source_line=decl.source_line,
                source_text=decl.source_text, text=decl.source_text.strip())


class ABBParser(GenericParser):
    def __init__(self):
        definition = Path(__file__).with_name("definition.yaml")
        super().__init__(yaml.safe_load(definition.read_text(encoding="utf-8")))

    def parse(self, script, program_name=""):
        program = super().parse(script, program_name)
        _resolve_speeds(program)
        resolve_starts(program)
        resolve_abb(program, script)
        annotate(program, script, "ABB")
        collect_frames(program, script)
        return program

    def _try_match(self, stripped, line_num, raw_line):
        # Anchor the command before the generic catch-all call_program pattern.
        code = stripped.split("!", 1)[0].strip()
        source = dict(source_line=line_num, source_text=raw_line)
        # RW6 Overview pp. 17–20: file header and module boundaries are not calls.
        if re.fullmatch(
            r"%%%|VERSION\s*:\s*1|LANGUAGE\s*:\s*ENGLISH|"
            r"MODULE\s+\w+(?:\s*\(SYSMODULE\))?|ENDMODULE|PROC\s+main\s*\(\s*\)|ENDPROC",
            code, re.I,
        ):
            return CommentAction(text="ABB structure: " + code, **source)
        if re.match(r"CONST\s+robtarget\b", code, re.IGNORECASE):
            return CommentAction(text="ABB target declaration not decoded: " + code, **source)
        if absolute := re.fullmatch(
            rf"MoveAbsJ\s+([^,\[\]]*),\s*({_AGGREGATE}|[^,]*)\s*,\s*({_AGGREGATE}|[^,]*)\s*,([^,;]*);?", code, re.I
        ):
            point, speed, zone, tool = (s.strip() for s in absolute.groups())
            issues = []
            if not point or re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)", point):
                issues.append(f"點位 {point!r} 不是有效的 jointtarget")
            if not speed:
                issues.append("缺速度（speeddata）")
            if not zone:
                issues.append("缺區域（zonedata）")
            if not tool.split("\\", 1)[0].strip():
                issues.append("缺工具（tooldata）")
            if issues:
                raise ValueError(f"ABB line {line_num}: {raw_line}\n" + "；".join(issues))
        move = re.fullmatch(
            rf"(MoveJ|MoveAbsJ|MoveL)\s+(\w+)\s*,\s*(\w+|{_AGGREGATE})\s*,\s*(\w+|{_AGGREGATE})\s*,\s*(\w+)"
            r"(?:\s*\\WObj\s*:=\s*(\w+))?\s*;?", code, re.IGNORECASE,
        )
        if move:
            command, point, speed, blend, tool, frame = move.groups()
            return MoveAction(
                motion_type=MotionType.LINEAR if command.upper() == "MOVEL" else MotionType.JOINT,
                target=Position(name=point, teaching_type=TeachingType.AXIS if command.upper() == "MOVEABSJ" else TeachingType.POSE), blend_mode=BlendMode.UNKNOWN,
                source_context=SourceMotionContext(
                    brand="ABB", coordinate_system=frame or "unspecified",
                    representation="jointtarget" if command.upper() == "MOVEABSJ" else "robtarget",
                    tool=tool, configuration="unresolved", group="unspecified",
                    frame=frame or "unspecified", speed_text=speed, blend=blend,
                ), **source,
            )
        if re.match(r"(?:MoveJ|MoveAbsJ|MoveL)\b", code, re.IGNORECASE):
            raise ValueError(f"ABB line {line_num}: unsupported motion syntax；來源速度待確認\n{raw_line}")
        wait = re.fullmatch(r"WaitTime\s+([+]?(?:\d+(?:\.\d*)?|\.\d+))\s*;?", code, re.IGNORECASE)
        if wait:
            return WaitTimeAction(duration=float(wait[1]) * 1000, **source)
        if not re.match(r"(?:SetDO|WaitDI)\b", code, re.IGNORECASE):
            # The generic {name} pattern searches for any token. Never discard
            # arguments, declarations or configuration by calling the first word.
            if re.match(r"MoveC\b", code, re.I):
                return parse_movec(code, line_num, raw_line)
            elif call := re.fullmatch(r"([A-Za-z][A-Za-z0-9_]{0,31})\s*;", code):
                if call[1].upper() not in _NON_CALLS:
                    return CallAction(program_name=call[1], **source)
            return RawAction(raw_text=stripped, **source)
        if re.search(r"\\(?:MaxTime|TimeFlag)\b", code, re.I):
            return abb_wait(code, line_num, raw_line)
        match = re.fullmatch(
            r"(SetDO|WaitDI)\s+([A-Za-z_][A-Za-z0-9_]*|\d+)\s*,\s*([01])\s*;?",
            code, re.IGNORECASE,
        )
        if not match:
            raise ValueError(
                f"ABB line {line_num}: unsupported digital I/O syntax; "
                "expected SetDO signal,0|1; or WaitDI signal,0|1;"
            )
        command, signal, value = match.groups()
        output = command.upper() == "SETDO"
        if signal.isdigit():
            # Preserve legacy numeric ABB inputs without widening port's type.
            cls = SetIOAction if output else WaitIOAction
            return cls(port=int(signal), value=value == "1", **source)
        cls = SetNamedDigitalOutputAction if output else WaitNamedDigitalInputAction
        return cls(signal=signal, value=value == "1", **source)
