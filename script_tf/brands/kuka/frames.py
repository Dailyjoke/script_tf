"""Source assignments, data references and BAS calls are different facts."""
import math
import re

from brands.kuka.dat import _NUMBER
from core.frames import XYZ_ANGLES, motion_events
from core.ir import FrameEvent, FramePose


def _literal(value, tool):
    body = re.fullmatch(r"\{\s*(?:FRAME\s*:)?([^{}]+)\}",value,re.I)
    if not body:
        return ()
    fields = {}
    for part in body[1].split(","):
        field = re.fullmatch(r"\s*([XYZABC])\s+(\S+)\s*",part,re.I)
        if not field or field[1].upper() in fields or not _NUMBER.fullmatch(field[2]):
            return ()
        fields[field[1].upper()] = float(field[2])
    if len(fields)!=6 or not all(map(math.isfinite,fields.values())):
        return ()
    return (FramePose("FLANGE" if tool else "WORLD","XYZABC",
                      tuple(fields[k] for k in "XYZABC"),XYZ_ANGLES),)


def collect(program, script):
    events = program.frame_events
    for n,raw in enumerate(script.splitlines(),1):
        code = raw.split(";")[0].strip()
        if m := re.fullmatch(r"BAS\s*\(\s*#(\w+)([^()]*)\)",code,re.I):
            slot = re.fullmatch(r"\s*,\s*(\d+)\s*",m[2])
            events.append(FrameEvent("bas",n,raw,"BAS",
                                     tool=slot[1] if slot and m[1].upper()=="TOOL" else None,
                                     frame=slot[1] if slot and m[1].upper()=="BASE" else None,
                                     attributes={"function":m[1],"args":m[2]}))
        elif m := re.fullmatch(r"FDAT_ACT\s*=\s*(.+)",code,re.I):
            events.append(FrameEvent("reference",n,raw,"FDAT_ACT",attributes={"rhs":m[1]}))
        elif m := re.fullmatch(r"(\$(TOOL|BASE)|(TOOL|BASE)_DATA\s*\[(\d+)\])\s*=\s*(.+)",code,re.I):
            tool = (m[2] or m[3]).upper()=="TOOL"
            value = m[5]
            ref = re.fullmatch(r"(TOOL|BASE)_DATA\s*\[(\d+)\]",value,re.I)
            poses = _literal(value,tool)
            slot = m[4]
            if slot:
                kind, note = "write", "槽位寫入，校正待核"
            elif ref and ref[1].upper()==m[2].upper():
                kind, note, slot = "select", "引用來源資料槽位", ref[2]
            elif poses:
                kind, note = "assign", "直接賦值，未寫入資料槽位"
            else:
                kind, note = "unknown", "未解析的來源設定"
            events.append(FrameEvent(kind,n,raw,m[1],slot if tool else None,None if tool else slot,
                                     poses,{"rhs":value},note+"，BAS 後生效設定待核"))
    resolved = {e.line for e in events if e.kind=="motion"}
    events.extend(m for m in motion_events(program) if m.line not in resolved)
    events.sort(key=lambda e:(e.origin!="DAT",e.line))
