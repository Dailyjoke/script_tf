"""Position section metadata is not an executable tool-file write."""
import re
from core.frames import XYZ_ANGLES, motion_events
from core.ir import FrameEvent, FramePose


def collect(program, script, points):
    events = program.frame_events
    for n, raw in enumerate(script.splitlines(),1):
        code = raw.strip()
        if m := re.fullmatch(r"///(TOOL|FRAME)\s+(\S+)",code):
            events.append(FrameEvent("select",n,raw,m[1],**{m[1].lower():m[2]}))
        elif m := re.fullmatch(r"SETTOOL\s+TL#\((\d+)\)\s+(P\d{5})",code):
            events.append(FrameEvent("write",n,raw,"SETTOOL",m[1],attributes={"variable":m[2]},
                                     diagnostic=f"工具槽位 {m[1]} 寫入，選配與校正未確認，不執行"))
        elif m := re.fullmatch(r"SETE\s+(P\d{5})\s+\(([1-6])\)\s+([+-]?\d+)",code):
            events.append(FrameEvent("component",n,raw,m[1],attributes={"index":m[2],"value":m[3],
                                                                         "unit":None}))
    for name, p in points.items():
        pulse = p["format"]=="PULSE"
        pose = FramePose(None if pulse else p["postype"], p["format"],tuple(p["values"]),
                         ("pulse",)*6 if pulse else XYZ_ANGLES)
        events.append(FrameEvent("point",p["source_line"],p["source_text"],name,p["tool"],p["frame"],
                                 (pose,),{"header_lines":p["header_lines"],"rconf":p["rconf"],
                                          "axes":"pulse" if pulse else "XYZ/RxRyRz"}))
    for m in motion_events(program):
        point = points.get(m.name)
        if point:
            m.attributes["point_line"] = point["source_line"]
            m.diagnostic = (f"TOOL {m.tool} 僅為選號，FRAME {m.frame or '未指定'}，"
                            + ("PULSE 未校正，禁止推算角度" if point["format"]=="PULSE" else
                               "BASE/RECTAN 按原值保留，不重複施加偏移，須與原始基準核對"))
        events.append(m)
    events.sort(key=lambda e:e.line)
