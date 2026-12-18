"""Conservative single-module RoboDK KRC4 DAT subset. No filesystem lookup."""
from dataclasses import dataclass
from decimal import Decimal
import math
import re

from core.ir import (BlendMode, BlendParameter, CartesianPose, FrameEvent, FramePose, JointPose, MotionType, MoveAction,
                     Position, RawAction, SourceMotionContext, TeachingType)

_NAME = r"[A-Za-z_][A-Za-z_0-9]{0,23}"
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?")
_MOTION = re.compile(rf"(PTP|LIN)\s+({_NAME})(?:\s+(C_DIS|C_PTP))?", re.I)
_ACT = re.compile(r"(FDAT_ACT|PDAT_ACT|LDAT_ACT|\$VEL\.CP)\s*=\s*(.+)", re.I)
_PARAMS = re.compile(r"BAS\s*\(\s*#(CP|PTP)_PARAMS\s*,\s*([^,()]+)\)", re.I)


@dataclass
class Declaration:
    kind: str
    line: int
    fields: dict[str, str]


def _module(text, dat):
    start, end = ("DEFDAT", "ENDDAT") if dat else ("DEF", "END")
    suffix = r"(?:\s+PUBLIC)?" if dat else r"\s*\(\s*\)"
    lines = [(n, s.partition(";")[0].strip()) for n, s in
             enumerate(text.lstrip("\ufeff").splitlines(), 1)]
    body = [(n, s) for n, s in lines if s and not s.startswith("&")]
    header = re.fullmatch(rf"{start}\s+({_NAME}){suffix}", body[0][1], re.I) if body else None
    if not header or body[-1][1].upper() != end or any(
        re.match(r"^(?:DEF|DEFDAT|END|ENDDAT)\b", s, re.I) for _, s in body[1:-1]
    ):
        raise ValueError(f"需單一完整 {start} / {end} 模組")
    return header[1].upper(), body[1:-1]


def _declarations(lines):
    result = {}
    for n, code in lines:
        match = re.fullmatch(rf"DECL\s+({_NAME})\s+({_NAME})\s*=\s*\{{(.*)\}}", code, re.I)
        if not match:
            raise ValueError(f"DAT L{n} 未支援的宣告：{code}")
        kind, key, body = match.groups()
        kind, key = kind.upper(), key.upper()
        if key in result:
            raise ValueError(f"DAT L{n} {key} 重複或衝突，首次宣告 DAT L{result[key].line}")
        tag, colon, rest = body.partition(":")
        if colon:
            allowed_tags = ("E6AXIS", "AXIS") if kind == "E6AXIS" else (kind,)
            if tag.strip().upper() not in allowed_tags:
                raise ValueError(f"DAT L{n} {key} 型別衝突：{tag} / {kind}")
            body = rest
        fields = {}
        for part in body.split(","):
            field = re.fullmatch(r"(\w+(?:\[\])?)\s+(.+)", part.strip())
            if not field or field[1].upper() in fields:
                raise ValueError(f"DAT L{n} {key} 欄位不完整或重複：{part}")
            fields[field[1].upper()] = field[2]
        result[key] = Declaration(kind, n, fields)
    return result


def _lookup(table, key, allowed):
    decl = table.get(key.upper())
    if decl is None:
        raise ValueError(f"DAT 未定義 {key}（{'/'.join(allowed)}）")
    if decl.kind not in allowed:
        raise ValueError(f"DAT L{decl.line} {key} 是 {decl.kind}，需要 {'/'.join(allowed)}")
    return decl


def _position(name, decl):
    axis = decl.kind == "E6AXIS"
    keys = ("A1","A2","A3","A4","A5","A6") if axis else "XYZABC"
    values = []
    for key in keys:
        raw = decl.fields.get(key, "")
        if not _NUMBER.fullmatch(raw) or not math.isfinite(float(raw)):
            raise ValueError(f"DAT L{decl.line} {name} 缺少或無法解析 {key}")
        values.append(float(raw))
    if axis:
        return Position(name=name, teaching_type=TeachingType.AXIS, joint=JointPose(values))
    # KSS SI p.85: A/B/C rotate about Z/Y/X. No target-frame conversion.
    x, y, z, a, b, c = values
    return Position(name=name, teaching_type=TeachingType.POSE,
                    cartesian=CartesianPose(x, y, z, c, b, a))


def _speed(joint, settings, data):
    # These BAS arguments are corroboration in this export profile, not a
    # general interpreter for controller BAS.SRC or a fallback for missing CP.
    kind = "PTP" if joint else "CP"
    sources = [(f"DAT L{data.line} VEL", data.fields.get("VEL", ""))]
    for key in ([kind] if joint else ["$VEL.CP", kind]):
        line, raw = settings.get(key, (None, ""))
        label = key if key.startswith("$") else f"BAS(#{kind}_PARAMS)"
        sources.append((f"SRC L{line} {label}" if line else label, raw))
    text = "；".join(f"{label}={raw or '缺值'}" for label, raw in sources)
    if all(_NUMBER.fullmatch(raw) and math.isfinite(float(raw)) for _, raw in sources):
        values = [Decimal(raw) for _, raw in sources]
        value = values[0]
        if len(set(values)) == 1 and (1 <= value <= 100 if joint else Decimal("0.001") <= value <= 2):
            return float(value if joint else value * 1000), text + (" %" if joint else " m/s")
    return None, "速度待確認（缺值、無效或衝突）：" + text


def _resolve(action, match, table, settings, program):
    command, name, blend = match.groups()
    joint = command.upper() == "PTP"
    if not joint and blend and blend.upper() == "C_PTP":
        raise ValueError("LIN 不支援 C_PTP")
    point = _lookup(table, name, ("E6AXIS", "E6POS") if joint else ("E6POS",))
    position = _position(name, point)
    kind = "PDAT" if joint else "LDAT"
    params = settings.get("PTP" if joint else "CP")
    refs = [f"{name} {point.kind} DAT L{point.line}"]
    links = {}
    for key in ("FDAT", kind):
        if key+"_ACT" not in settings:
            raise ValueError(f"缺少 {key}_ACT 關聯")
        line, ref = settings[key+"_ACT"]
        if params and line > params[0]:
            raise ValueError(f"SRC L{line} {key}_ACT 在 BAS L{params[0]} 之後，關聯待確認")
        decl = _lookup(table, ref, (key,))
        refs.append(f"SRC L{line} {key}_ACT={ref} → DAT L{decl.line}")
        links[key] = decl
    fd = links["FDAT"]
    tool, base = (fd.fields.get(k, "") for k in ("TOOL_NO", "BASE_NO"))
    if not tool.isdigit() or not base.isdigit():
        raise ValueError(f"DAT L{fd.line} FDAT TOOL_NO / BASE_NO 待確認")
    speed, text = _speed(joint, settings, links[kind])
    program.positions[name] = position
    program.metadata[f"kuka_ref:{action.source_line}"] = "；".join(refs)
    apo = tuple(BlendParameter(f"{settings[kind+'_ACT'][1]}.{key}", value, "待核",
                               links[kind].line, "DAT")
                for key, value in links[kind].fields.items() if key.startswith("APO_"))
    program.frame_events.append(FrameEvent(
        "motion", action.source_line, action.source_text, name, tool, base,
        attributes={"fdat_line":fd.line,"fdat":settings["FDAT_ACT"][1],
                    "fdat_act_line":settings["FDAT_ACT"][0],"point_line":point.line,
                    "bas_line":params[0] if params else None,"ipo_frame":fd.fields.get("IPO_FRAME")},
        diagnostic=f"FDAT DAT L{fd.line} Tool {tool} Base {base}，BAS 後生效位姿待核，禁止重複套用"))
    return MoveAction(
        source_line=action.source_line, source_text=action.source_text,
        motion_type=MotionType.JOINT if joint else MotionType.LINEAR, target=position,
        velocity=None if joint else speed, velocity_percent=speed if joint else None,
        blend_mode=BlendMode.CONTINUOUS if blend else BlendMode.UNKNOWN,
        source_context=SourceMotionContext(
            brand="KUKA", coordinate_system=base, representation=point.kind,
            tool=tool, frame=base, configuration="unresolved", group="unspecified",
            speed_text=text, blend=blend, motion_data=settings[kind+"_ACT"][1], apo_data=apo,
        ),
    )


def resolve_pair(program, src, dat):
    module, _ = _module(src, False)
    data_module, lines = _module(dat, True)
    if module != data_module:
        raise ValueError(f"SRC DEF {module} 與 DAT DEFDAT {data_module} 不符")
    table = _declarations(lines)
    dat_rows = dat.splitlines()
    for key, decl in table.items():
        fields = decl.fields
        raw = dat_rows[decl.line-1]
        if decl.kind == "FDAT":
            program.frame_events.append(FrameEvent(
                "definition", decl.line, raw, key, fields.get("TOOL_NO"), fields.get("BASE_NO"),
                attributes=fields, origin="DAT"))
        elif decl.kind in ("E6AXIS","E6POS"):
            axis = decl.kind=="E6AXIS"
            keys = ("A1","A2","A3","A4","A5","A6") if axis else "XYZABC"
            if all(_NUMBER.fullmatch(fields.get(k,"")) and math.isfinite(float(fields[k])) for k in keys):
                pose = FramePose(None if axis else "FDAT", "A1-A6" if axis else "XYZABC",
                                 tuple(float(fields[k]) for k in keys),
                                 ("deg",)*6 if axis else ("mm",)*3+("deg",)*3)
                program.frame_events.append(FrameEvent("point",decl.line,raw,key,poses=(pose,),
                                                        attributes=fields,origin="DAT"))
    program.metadata["kuka_dat"] = module

    # Only consume explicit settings of this straight-line motion block.
    # A motion, wait, control transfer or unknown statement ends the block.
    settings = {}
    for i, action in enumerate(program.actions):
        code = action.source_text.partition(";")[0].strip()
        if not code or re.fullmatch(r"\$BWDSTART\s*=\s*FALSE", code, re.I):
            continue
        setting = _ACT.fullmatch(code) or _PARAMS.fullmatch(code)
        if setting:
            key = setting[1].upper()
            settings[key] = (action.source_line, setting[2].strip())
            continue
        motion = _MOTION.fullmatch(code)
        if motion and isinstance(action, RawAction):
            try:
                program.actions[i] = _resolve(action, motion, table, settings, program)
            except ValueError as exc:
                action.warning = str(exc)
                program.metadata[f"kuka_error:{action.source_line}"] = action.warning
        settings.clear()
