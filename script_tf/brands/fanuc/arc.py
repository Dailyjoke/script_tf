"""Join a numbered C and its physical continuation before rendering LS drafts."""
from dataclasses import replace
import re

from core.arc import validate_arc
from core.fanuc_source import parse_positions
from core.ir import ArcAction, CartesianPose, JointPose, MoveAction, Position, TeachingType


def join_circular(program, rows, script):
    starts = {n:text for n,_,text in rows if re.match(r"C\s+",text,re.I)}
    if not starts:
        return
    if len(re.findall(r"(?m)^/MN\s*$",script))!=1 or len(re.findall(r"(?m)^/POS\s*$",script))!=1:
        raise ValueError(f"FANUC line {min(starts)}: 圓弧需要單一 /MN 與 /POS 區段")
    points = parse_positions(script)
    actions = program.actions
    result = []
    skip = set()
    for i,a in enumerate(actions):
        n = a.source_line
        if n in skip:
            continue
        if n not in starts:
            result.append(a)
            continue
        prefix = f"FANUC line {n}: 圓弧"
        via = re.fullmatch(r"C\s+P\[(\d+)\]", starts[n])
        tail = actions[i+1] if i+1<len(actions) else None
        end = tail and re.fullmatch(r"\s*P\[(\d+)\]\s+(\d+(?:\.\d+)?)mm/sec\s+(FINE|CNT\d+)\s*;\s*",tail.source_text)
        if not via or not end or tail.source_line!=n+1 or a.source_text.rstrip().endswith(";"):
            raise ValueError(prefix+"缺少完整經過點或終點續行，或含未支援修飾")
        prev = result[-1] if result else None
        start = prev and re.match(r"\s*(?:\d+\s*:\s*)?[JL]\s+P\[(\d+)\]",prev.source_text)
        if not isinstance(prev,MoveAction) or not start:
            raise ValueError(prefix+"缺少可確認的前一定位點")
        positions, types, frames, definitions = [], [], [], []
        for k,key in enumerate((start[1],via[1],end[1])):
            p = points.get(key)
            if not p or (k and p.kind!="cartesian"):
                raise ValueError(prefix+f"P[{key}] 未定義、重複或點型錯誤")
            frame = re.search(r"UF\s*:\s*(\d+)\s*,\s*UT\s*:\s*(\d+)",p.raw)
            if not frame:
                raise ValueError(prefix+"缺 UF/UT")
            frames.append(frame.groups())
            definitions.append(p.raw.strip())
            pos = Position(name=f"P[{key}]")
            if p.kind=="joint":
                pos.teaching_type, pos.joint = TeachingType.AXIS, JointPose(list(p.values))
            else:
                pos.teaching_type, pos.cartesian = TeachingType.POSE, CartesianPose(*p.values)
            positions.append(pos)
            types.append(p.kind)
        if len(set(frames))!=1:
            raise ValueError(prefix+"UF/UT 不一致")
        uf,ut = frames[0]
        ctx = prev.source_context
        if ctx.frame not in (uf,"unspecified") or ctx.tool not in (ut,"unspecified"):
            raise ValueError(prefix+"UF/UT 與選號衝突")
        result.append(validate_arc(ArcAction(
            source_line=n, source_lines=(n,n+1), source_text=a.source_text+"\n"+tail.source_text,
            start_point=positions[0],via_point=positions[1],target=positions[2],
            point_types=tuple(types), point_lines=(prev.source_line,n,n+1), point_sources=tuple(definitions),
            velocity=float(end[2]), speed_line=n+1,
            source_context=replace(ctx, coordinate_system=uf, frame=uf, tool=ut,
                                   representation="GP1 /POS",speed_text=end[2]+"mm/sec",blend=end[3]))))
        skip.add(n+1)
    program.actions = result
