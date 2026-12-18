"""KRC4 DAT postprocessor subset: inline CIRC after a paired positioning move."""
from dataclasses import replace
import math
import re

from core.arc import validate_arc
from core.ir import (ArcAction, CartesianPose, CommentAction, MoveAction, Position,
                     TeachingType)


def _point(raw, name, prefix):
    values = {}
    for item in raw.split(","):
        field = re.fullmatch(r"\s*([XYZABC])\s+([+-]?\d+(?:\.\d+)?)\s*",item.upper())
        if not field or field[1] in values or not math.isfinite(float(field[2])):
            raise ValueError(prefix+"內嵌點分量無效或重複")
        values[field[1]]=float(field[2])
    if len(values)!=6:
        raise ValueError(prefix+"缺少 XYZABC，不能補值")
    return Position(name=name,teaching_type=TeachingType.POSE,
                    cartesian=CartesianPose(*(values[k] for k in "XYZCBA")))


def resolve_circles(program):
    prev = speed = speed_line = None
    for i, action in enumerate(program.actions):
        code = action.source_text.split(";",1)[0].strip()
        if not code or isinstance(action,CommentAction):
            continue
        n = action.source_line
        if re.match(r"CIRC\b",code,re.I):
            prefix=f"KUKA line {n}: 圓弧"
            m=re.fullmatch(r"CIRC\s+\{([^{}]+)\}\s*,\s*\{([^{}]+)\}(?:\s+(C_DIS))?",code,re.I)
            if not m:
                raise ValueError(prefix+"需要兩個內嵌點，或含不支援的圓弧選項")
            if not isinstance(prev,MoveAction) or not (prev.target.cartesian or prev.target.joint):
                raise ValueError(prefix+"前一教點或 DAT 缺失。"+getattr(prev,"warning",""))
            ctx=prev.source_context
            arc=ArcAction(
                source_line=n,source_lines=(n,),source_text=action.source_text,
                start_point=prev.target,via_point=_point(m[1],f"Aux@L{n}",prefix),
                target=_point(m[2],f"End@L{n}",prefix),
                point_lines=(prev.source_line,n,n),point_types=(ctx.representation,"XYZABC","XYZABC"),
                point_sources=(program.metadata.get(f"kuka_ref:{prev.source_line}",prev.source_text),m[1],m[2]),
                velocity=float(speed)*1000 if speed is not None else None,speed_line=speed_line,
                source_context=replace(ctx,representation="XYZABC",motion_data=None,blend=m[3],
                                       speed_text=f"$VEL.CP={speed} m/s" if speed else "缺 $VEL.CP"))
            program.actions[i]=validate_arc(arc)
        if setting:=re.fullmatch(r"\$VEL\.CP\s*=\s*(\d+(?:\.\d+)?)",code,re.I):
            speed,speed_line=setting[1],n
        elif not re.fullmatch(r"(?:\$BWDSTART\s*=\s*FALSE|[PF]DAT_ACT\s*=\s*\w+|"
                              r"BAS\(\s*#PTP_PARAMS\s*,\s*[\d.]+\s*\)|PTP\s+\w+(?:\s+C_PTP)?)",code,re.I):
            speed=speed_line=None
        prev=action
