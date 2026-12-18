"""The inline RAPID subset uses numeric arrays with nested delimiters."""
import json
import math
import re

from core.arc import validate_arc
from core.ir import (ArcAction, CommentAction, JointPose, MoveAction, Position,
                     QuaternionPose, SourceMotionContext, TeachingType)


def _arrays(value, sizes):
    if (not isinstance(value,list) or len(value)!=len(sizes)
            or any(not isinstance(row,list) or len(row)!=size for row,size in zip(value,sizes))
            or any(type(x) not in (int,float) or not math.isfinite(x) for row in value for x in row)):
        raise ValueError("點型或分量錯誤")
    return value


def _inline(value, name):
    xyz,quat,conf,ext = _arrays(value,(3,4,4,6))
    if not math.isclose(math.hypot(*quat),1,abs_tol=1e-5) or not all(float(x).is_integer() for x in conf):
        raise ValueError("robtarget 姿態或組態無效")
    return Position(name=name,teaching_type=TeachingType.POSE,
                    cartesian=QuaternionPose(*xyz,tuple(quat),tuple(conf),tuple(ext)))


def parse_movec(code, line, raw):
    try:
        args = code[5:].strip()
        points = []
        decoder = json.JSONDecoder()
        for role in ("CirPoint","ToPoint"):
            value, end = decoder.raw_decode(args)
            points.append(_inline(value,f"{role}@L{line}"))
            rest = args[end:].lstrip()
            if not rest.startswith(","):
                raise ValueError("缺少分隔符")
            args = rest[1:].lstrip()
        tail = re.fullmatch(r"(\w+|\[[^\[\]]+\])\s*,\s*(\w+|\[[^\[\]]+\])\s*,\s*(\w+)"
                            r"(?:\s*\\WObj\s*:=\s*(\w+))?\s*;",args,re.I)
        if not tail:
            raise ValueError("速度、區域、工具或座標格式未支援")
        speed,zone,tool,frame = tail.groups()
        return ArcAction(source_line=line,source_text=raw,source_lines=(line,),speed_line=line,
                         via_point=points[0],target=points[1],
                         source_context=SourceMotionContext("ABB",frame or "未指定","robtarget",tool,
                                                            "robconf","未指定",frame or "未指定",speed,zone))
    except (ValueError,OverflowError) as exc:
        raise ValueError(f"ABB line {line}: 圓弧需要兩個完整內嵌 robtarget。{exc}\n{raw}") from exc


def resolve_starts(program):
    prev = None
    for a in program.actions:
        if isinstance(a,ArcAction):
            prefix = f"ABB line {a.source_line}: 圓弧"
            if not isinstance(prev,MoveAction) or not prev.target.name:
                raise ValueError(prefix+"前一定位點不明")
            name = prev.target.name
            kind = prev.source_context.representation
            if (a.source_context.tool,a.source_context.frame)!=(prev.source_context.tool,prev.source_context.frame):
                raise ValueError(prefix+"起點工具或工件座標不一致")
            pattern = rf"(?:PERS|CONST)\s+{kind}\s+{re.escape(name)}\s*:=\s*(\[.*\])\s*;"
            matches = [(row,m) for row in program.actions
                       if (m:=re.fullmatch(pattern,row.source_text.split("!",1)[0].strip(),re.I))]
            if len(matches)!=1:
                raise ValueError(prefix+f"起點 {name} 未定義、重複或點型不符")
            try:
                decl,match=matches[0]
                value=json.loads(match[1])
                if kind=="jointtarget":
                    axes,_=_arrays(value,(6,6))
                    a.start_point=Position(name=name,teaching_type=TeachingType.AXIS,joint=JointPose(axes))
                else:
                    a.start_point=_inline(value,name)
            except (ValueError,OverflowError) as exc:
                raise ValueError(prefix+"起點資料無效") from exc
            a.point_types=(kind,"robtarget","robtarget")
            a.point_sources=(f"L{decl.source_line} {decl.source_text}", "CirPoint", "ToPoint")
            a.point_lines=(prev.source_line,a.source_line,a.source_line)
            validate_arc(a)
        if not isinstance(a,CommentAction) or not a.source_text.strip().startswith("!"):
            prev=a
