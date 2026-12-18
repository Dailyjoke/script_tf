"""RW6 tooldata and wobjdata literals. PERS initial values are source evidence."""
import json
import math
import re

from core.frames import motion_events
from core.ir import FrameEvent, FramePose


def vector(value, size):
    if (not isinstance(value,list) or len(value)!=size or
            any(type(v) not in (int,float) or not math.isfinite(v) for v in value)):
        raise ValueError("分量無效")
    return tuple(value)


def pose(value, basis):
    if not isinstance(value,list) or len(value)!=2:
        raise ValueError("位姿不完整")
    xyz = vector(value[0],3)
    quat = vector(value[1],4)
    if not math.isclose(math.hypot(*quat),1,abs_tol=1e-5):
        raise ValueError("四元數長度無效")
    return FramePose(basis,"XYZ + quaternion(q1,q2,q3,q4)",xyz+quat,("mm",)*3+("1",)*4)


def decode(e, kind, value):
    if not isinstance(value,list) or not value:
        raise ValueError("資料不完整")
    if kind=="robtarget":
        if len(value)!=4:
            raise ValueError("robtarget 缺件")
        e.attributes.update(conf=vector(value[2],4),extax=vector(value[3],6))
        e.poses = (pose(value[:2],"oframe"),)
        return
    if kind=="jointtarget":
        if len(value)!=2:
            raise ValueError("jointtarget 缺件")
        e.attributes.update(extax=vector(value[1],6))
        e.poses = (FramePose(None,"robax",vector(value[0],6),("deg",)*6),)
        return
    if type(value[0]) is not bool:
        raise ValueError("robhold 未知")
    e.attributes["robhold"] = value[0]
    if kind=="tooldata" and len(value)==3:
        e.attributes["tload"] = value[2]
        e.poses = (pose(value[1],"WRIST" if value[0] else "WORLD"),)
    elif kind=="wobjdata" and len(value)==5 and type(value[1]) is bool and isinstance(value[2],str):
        e.attributes.update(ufprog=value[1],ufmec=value[2])
        base = ("WRIST" if value[0] else "WORLD") if value[1] else None
        e.poses = (pose(value[3],base),pose(value[4],"uframe"))
    else:
        raise ValueError("工具／工作物件欄位未確認")
    e.diagnostic = f"{kind} 具名初值，非槽位選擇，校正待核"


def collect(program, script):
    definitions = {}
    routine = False
    single_module = len(re.findall(r"(?im)^\s*MODULE\b",script))<=1
    for n, raw in enumerate(script.splitlines(),1):
        if re.match(r"\s*(?:LOCAL\s+)?(?:PROC|FUNC|TRAP)\b",raw,re.I):
            routine = True
        elif re.match(r"\s*END(?:PROC|FUNC|TRAP)\b",raw,re.I):
            routine = False
        m = re.fullmatch(r"\s*(?:LOCAL\s+|TASK\s+)?(PERS|CONST|VAR)\s+"
                         r"(tooldata|wobjdata|robtarget|jointtarget)\s+(\w+)(.*)",raw,re.I)
        if not m:
            continue
        kind = m[2].lower()
        data = kind in ("tooldata","wobjdata")
        e = FrameEvent("definition" if data else "point",n,raw,m[3],
                       attributes={"type":kind,"storage":m[1],"module_scope":single_module and not routine})
        program.frame_events.append(e)
        try:
            literal = re.fullmatch(r"\s*:=\s*(\[.*\])\s*;\s*(?:!.*)?",m[4])
            if not literal:
                raise ValueError("未支援的初值")
            # Only logical keywords outside string literals are JSON booleans.
            text = re.sub(r'"[^"]*"|\b(?:true|false)\b',
                          lambda v:v[0] if v[0].startswith('"') else v[0].lower(),literal[1],flags=re.I)
            decode(e,kind,json.loads(text))
        except (ValueError,OverflowError,RecursionError) as error:
            e.kind = "unknown"
            e.diagnostic = f"{kind} 待確認，{error}"
        if data:
            definitions.setdefault((kind,m[3].lower()),[]).append(e)
    for m in motion_events(program):
        for key,ref in (("tooldata",m.tool),("wobjdata",m.frame)):
            matches = definitions.get((key,(ref or "").lower()),[])
            if len(matches)==1 and matches[0].kind=="definition" and matches[0].attributes["module_scope"]:
                m.attributes[key+"_line"] = matches[0].line
        tool_line = m.attributes.get("tooldata_line")
        frame_line = m.attributes.get("wobjdata_line")
        m.diagnostic = (f"運動引用工具 {m.tool or '未知'}（{'L'+str(tool_line) if tool_line else '定義待核'}）、"
                        f"工作物件 {m.frame or '未知'}（{'L'+str(frame_line) if frame_line else '定義待核'}），"
                        "有效設定待核，不重複施加偏移")
        program.frame_events.append(m)
