"""Single isolated MOVC group; do not segment a longer chain into triples."""
import math
import re

from core.arc import validate_arc
from core.ir import ArcAction, SourceMotionContext
from core.yaskawa_speed import source_mm_s


def parse_group(instructions,index,program,points,unit):
    first=instructions[index][0]
    prefix=f"YASKAWA line {first}: 圓弧 MOVC "
    group=instructions[index:index+3]
    prior=instructions[index-1][2] if index else ""
    following=next((cmd for _,_,cmd in instructions[index+3:] if not cmd.startswith("'")), "")
    if (len(group)!=3 or not re.match(r"MOV[JL]\s",prior)
            or not re.match(r"(?:END$|MOV[JL]\s|TIMER\s|DOUT\s|WAIT\s)",following)):
        raise ValueError(prefix+"未確認獨立三點組或前一定位，不能切分長鏈")
    names, speeds, contexts, levels = [], [], [], []
    for n,raw,text in group:
        match=re.fullmatch(r"MOVC\s+(C\d{5})\s+V=(\d+(?:\.\d+)?)(?:\s+(PL=[0-8]))?",text)
        if not match:
            raise ValueError(prefix+f"L{n} 不連續、缺點或參數未支援。{raw}")
        name=match[1]
        info=points.get(name)
        if not info or info["format"]!="RECTAN" or info["postype"]!="BASE":
            raise ValueError(prefix+f"L{n} {name} 未定義或非 BASE/RECTAN")
        names.append(name)
        speeds.append(match[2])
        levels.append(match[3])
        contexts.append((info["tool"],info["frame"],info["header_lines"]["format"]))
    if len(set(contexts))!=1 or len(set(names))!=3:
        raise ValueError(prefix+"點位重複或工具、座標區段不一致")
    speed=float(speeds[0])
    if not math.isfinite(speed) or speed<=0 or any(float(v)!=speed for v in speeds):
        raise ValueError(prefix+"速度不一致或無效，不合併")
    tool,frame,_=contexts[0]
    return validate_arc(ArcAction(
        source_line=first,source_lines=tuple(row[0] for row in group),
        source_text="\n".join(row[1] for row in group),
        start_point=program.positions[names[0]],via_point=program.positions[names[1]],target=program.positions[names[2]],
        point_lines=tuple(points[k]["source_line"] for k in names),point_types=("BASE/RECTAN",)*3,
        point_sources=tuple(points[k]["source_text"] for k in names),
        velocity=source_mm_s(speed,unit),speed_line=first,
        source_context=SourceMotionContext("YASKAWA","BASE","RECTAN",tool,
            " / ".join(points[k]["rconf"] for k in names),program.metadata["yaskawa.group1"],
            frame or "未指定"," / ".join("V="+v for v in speeds),
            blend=" / ".join(v or "未指定" for v in levels) if any(levels) else None)))
