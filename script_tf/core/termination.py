"""Source stop/approximation evidence only. No target equivalence table."""
import math
import re

from core.ir import ArcAction, BlendMode, BlendParameter, MoveAction, PathTermination

# RW6 3HAC050917 §3.102. Predefined TCP, orientation/external distance,
# angular zone. z0 is a fly-by point.
_ZONES = {
    "z0": ("0.3","0.3","0.03"), "z1": ("1","1","0.1"), "z5": ("5","8","0.8"),
    "z10": ("10","15","1.5"), "z15": ("15","23","2.3"), "z20": ("20","30","3.0"),
    "z30": ("30","45","4.5"), "z40": ("40","60","6.0"), "z50": ("50","75","7.5"),
    "z60": ("60","90","9.0"), "z80": ("80","120","12"), "z100": ("100","150","15"),
    "z150": ("150","225","23"), "z200": ("200","300","30"),
}
_FIELDS = ("finep","pzone_tcp","pzone_ori","pzone_eax","zone_ori","zone_leax","zone_reax")
_UNITS = ("bool","mm","mm","mm","deg","mm","deg")


def _zones(script):
    zones = {}
    # Resolve only unique module-level constants. A local symbol must not
    # supply an unrelated routine's zone, even if the spelling matches.
    local = False
    single_module = len(re.findall(r"(?im)^\s*MODULE\b", script)) <= 1
    for n, row in enumerate(script.splitlines(), 1):
        if re.match(r"\s*(?:LOCAL\s+)?(?:PROC|FUNC|TRAP)\b", row, re.I):
            local = True
        elif re.match(r"\s*END(?:PROC|FUNC|TRAP)\b", row, re.I):
            local = False
        m = re.fullmatch(r"\s*(?:LOCAL\s+|TASK\s+)?(CONST|VAR|PERS)\s+zonedata\s+(\w+)(.*)",
                         row.split("!")[0], re.I)
        if m:
            name = m[2].lower()
            literal = re.fullmatch(r"\s*:=\s*(\[[^\[\]]+\])\s*;\s*", m[3])
            usable = single_module and not local and name not in zones and m[1].upper()=="CONST"
            zones[name] = (literal[1], n) if usable and literal else None
    return zones


def _abb(raw, line, zones):
    name = raw.lower()
    origin = "source"
    if name in zones:
        if not zones[name]:
            return BlendMode.UNKNOWN, ()
        raw, line = zones[name]
    elif name == "fine":
        return BlendMode.FINE, ()
    elif name in _ZONES:
        tcp, dist, angle = _ZONES[name]
        raw = f"[FALSE,{tcp},{dist},{dist},{angle},{dist},{angle}]"
        origin, line = "RW6", None
    if not raw.startswith("["):
        return BlendMode.UNKNOWN, ()
    values = [v.strip() for v in raw[1:-1].split(",")]
    if (len(values)!=7 or values[0].upper() not in {"TRUE","FALSE"} or
            any(not re.fullmatch(r"\+?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?", v)
                or not math.isfinite(float(v)) for v in values[1:])):
        return BlendMode.UNKNOWN, ()
    params = tuple(BlendParameter(k,v,u,line,origin) for k,v,u in zip(_FIELDS,values,_UNITS))
    return (BlendMode.FINE if values[0].upper()=="TRUE" else BlendMode.CONTINUOUS), params


def _assignments(script):
    for n, row in enumerate(script.splitlines(), 1):
        m = re.fullmatch(r"\s*\$APO\.(CDIS|CPTP)\s*=\s*(.+)",row.split(";")[0],re.I)
        if m:
            key = m[1].upper()
            yield BlendParameter("$APO."+key, m[2].strip(), "mm" if key=="CDIS" else "%", n, "SRC")


def annotate(program, script, brand):
    zones = _zones(script) if brand=="ABB" else {}
    assignments = list(_assignments(script)) if brand=="KUKA" else []
    for a in program.actions:
        if not isinstance(a, MoveAction) or not a.source_context:
            continue
        raw = a.source_context.blend
        token = (raw or "").upper()
        line = a.source_line
        command = re.sub(r"^\s*\d+\s*:\s*", "", a.source_text).split()[0]
        params = ()
        mode = BlendMode.UNKNOWN
        if brand=="FANUC":
            if isinstance(a,ArcAction):
                line = a.source_lines[-1]
            if token=="FINE":
                mode = BlendMode.FINE
            elif re.fullmatch(r"CNT\d+",token):
                params = (BlendParameter("CNT",token[3:],"index",line),)
                if len(token)<=6 and int(token[3:])<=100:
                    mode = BlendMode.CONTINUOUS
        elif brand=="ABB" and raw:
            mode, params = _abb(raw, line, zones)
        elif brand=="YASKAWA" and raw and isinstance(a,ArcAction):
            levels = token.split(" / ")
            params = tuple(BlendParameter("PL",v.removeprefix("PL="),"level",n)
                           for n,v in zip(a.source_lines,levels))
            if len(set(levels))==1:
                mode = BlendMode.FINE if levels[0]=="PL=0" else BlendMode.CONTINUOUS
        elif brand=="YASKAWA" and raw:
            mode = BlendMode.FINE if token=="PL=0" else BlendMode.CONTINUOUS
            params = (BlendParameter("PL",token[3:],"level",line),)
        elif brand=="KUKA":
            if token in {"C_DIS","C_ORI","C_VEL"} or (token=="C_PTP" and command.upper()=="PTP"):
                mode = BlendMode.CONTINUOUS
            # Lexical evidence only. BAS and intervening logic can overwrite $APO.
            key = "$APO."+token.replace("_","")
            prior = next((p for p in reversed(assignments) if p.line<line and p.name==key),None)
            params = a.source_context.apo_data + ((prior,) if prior else ())
        a.blend_mode = mode
        a.blend_radius = None
        a.termination = PathTermination(raw, line, command, params)


def describe(action):
    term = action.termination
    label = {BlendMode.UNKNOWN:"未知", BlendMode.FINE:"精確定位意圖",
             BlendMode.CONTINUOUS:"指定逼近"}[action.blend_mode]
    text = f"{action.source_context.brand} {term.motion} {term.raw or '未指定'}（{label}），目標停止／逼近待映射"
    if term.parameters:
        evidence = "、".join(f"{p.origin}{' L'+str(p.line) if p.line else ''} {p.name}={p.value} {p.unit}"
                            for p in term.parameters)
        text += "；"+evidence
        if action.source_context.brand=="KUKA":
            text += "（宣告／前序設定，生效值待核）"
    return text
