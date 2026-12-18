"""LS frame instructions (§4.13) and the independent GP1 teaching context."""
import re

from core.fanuc_source import parse_positions, source_rows
from core.frames import motion_events, XYZ_ANGLES
from core.ir import FrameEvent, FramePose


def collect(program, script):
    events = program.frame_events
    for n, raw, code in source_rows(script)[0]:
        hint = re.match(r"!\s*(U[FT]\d+)\s*:", code, re.I)
        if hint:
            events.append(FrameEvent("comment",n,raw,hint[1],diagnostic="註解數值不構成槽位寫入或校正"))
            continue
        code = code.split("!")[0].strip().rstrip(";").strip()
        m = re.fullmatch(r"(UTOOL|UFRAME)(_NUM|\[\s*(\d+)\s*\])\s*=\s*(.*)",code,re.I)
        if not m:
            continue
        key = "tool" if m[1].upper()=="UTOOL" else "frame"
        slot, value = m[3], m[4]
        name = m[1].upper()+m[2].upper()
        if slot:
            events.append(FrameEvent("write",n,raw,name,**{key:slot},attributes={"rhs":value},
                                     diagnostic=f"來源槽位寫入 {value}，未解析校正值，禁止搬用"))
        else:
            literal = value if value.isdigit() else None
            events.append(FrameEvent("select" if literal else "unknown",n,raw,name,**{key:literal},
                                     diagnostic="" if literal else "動態選號未知"))
    points = {}
    for key, point in parse_positions(script).items():
        if not point:
            continue
        def field(label):
            matches = list(re.finditer(r"\b"+label+r"\s*:\s*(\d+)\b",point.raw))
            if len(matches)==1:
                return matches[0][1], point.line+point.raw.count("\n",0,matches[0].start())
            return None, None
        uf, uf_line = field("UF")
        ut, ut_line = field("UT")
        pose = (FramePose("UF "+uf if uf else None,"XYZWPR",point.values,XYZ_ANGLES)
                if point.kind=="cartesian" else FramePose(None,"J1-J6",point.values,("deg",)*6))
        e = FrameEvent("point",uf_line or ut_line or point.line,point.raw,"P["+key+"]",ut,uf,(pose,),
                       {"UF_line":uf_line,"UT_line":ut_line})
        points[key] = e
        events.append(e)
    for m in motion_events(program):
        point = points.get(m.name)
        if point:
            m.attributes.update(point_line=point.line,UT=point.tool,UF=point.frame)
            if None in (m.tool,m.frame,point.tool,point.frame):
                m.diagnostic = f"教點 L{point.line} UF/UT 或選號未確認"
            elif (m.tool,m.frame)!=(point.tool,point.frame):
                m.diagnostic = (f"教點 L{point.line} UF/UT 不一致，點位 {point.frame}/{point.tool}，"
                                f"選號 {m.frame}/{m.tool}，不可採用")
        events.append(m)
