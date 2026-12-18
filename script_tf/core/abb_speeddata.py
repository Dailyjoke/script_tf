"""RW6 3HAC050917-001 AC §3.75 pp. 1763–65. Review-only MoveL speeds."""
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re

# Fixed TCP presets only. vmax is system-dependent; vlin* is not a TCP speed.
_PRESETS = frozenset((5,10,20,30,40,50,60,80,100,150,200,300,400,500,600,800,
                      1000,1500,2000,2500,3000,4000,5000,6000,7000))
_FIELDS = ("v_tcp","v_ori","v_leax","v_reax")
_NUM = r"[+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?"
_CONST = re.compile(
    r"\s*CONST\s+speeddata\s+([a-z][a-z0-9_]{0,31})\s*:=\s*\[\s*"
    + r"\s*,\s*".join([f"({_NUM})"]*4) + r"\s*\]\s*;\s*", re.I | re.ASCII)


@dataclass(frozen=True)
class SpeedCandidate:
    operand: str
    issue: str | None = None
    provenance: str | None = None


def _number(value):
    if isinstance(value,bool) or not isinstance(value,(int,float,Decimal)):
        raise ValueError("numeric field required")
    v = Decimal(str(value))
    # Conservative numeric representation guard, not an axis or cell speed limit.
    if not v.is_finite() or v < 0 or (v and not Decimal("1.40129846E-45") <= v <= Decimal("3.40282346E38")):
        raise ValueError("invalid speed")
    return v


def _text(v):
    if not v:
        return "0"
    text = format(v,"f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _literal(record,tcp):
    name = ""
    if isinstance(record,str):
        # Expand only the verified literal. Never insert arbitrary RAPID text
        # or introduce names into the target module.
        match = _CONST.fullmatch(record)
        if not match:
            raise ValueError("expected one literal CONST speeddata")
        name = " "+match[1]
        record = tuple(Decimal(x) for x in match.groups()[1:])
    elif isinstance(record,Mapping) and record.keys()==set(_FIELDS):
        record = tuple(record[field] for field in _FIELDS)
    if not isinstance(record,(list,tuple)) or len(record)!=4:
        raise ValueError("incomplete record")
    values = tuple(_number(v) for v in record)
    if values[0]!=tcp:
        raise ValueError("v_tcp mismatch")
    return "["+",".join(map(_text,values))+"]",name


def linear_speed(velocity, mapping=None) -> SpeedCandidate:
    """Resolve one MoveL operand. Explicit records take priority over presets."""
    if velocity is None:
        return SpeedCandidate("<速度>")
    try:
        tcp = _number(Decimal(velocity) if isinstance(velocity,str) else velocity)
        if not tcp:
            raise ValueError("zero TCP speed")
    except (ValueError,InvalidOperation):
        return SpeedCandidate("<速度>", "TODO_ABB_SPEEDDATA 來源 v_tcp 無效，線速度待確認")
    fact = f"v_tcp={_text(tcp)} mm/s"
    invalid = ""
    try:
        if mapping is not None:
            if not isinstance(mapping,Mapping):
                raise ValueError("expected a speed map")
            matches = []
            for key, record in mapping.items():
                if isinstance(key,str) and re.fullmatch(_NUM,key,re.ASCII):
                    key = Decimal(key)
                if _number(key) == tcp:
                    matches.append(record)
            if len(matches)>1:
                raise ValueError("ambiguous speed mapping")
            if matches:
                literal,name = _literal(matches[0],tcp)
                return SpeedCandidate(literal, provenance=f"明示 speeddata{name} {literal}，{fact}，現場適用性待核")
        if tcp in _PRESETS:
            return SpeedCandidate(f"v{int(tcp)}")
    except (ValueError,InvalidOperation):
        invalid = "明示映射無效或與來源不符，"
    return SpeedCandidate(f"<speeddata {fact} 待確認>",
                          f"TODO_ABB_SPEEDDATA {invalid}保留 {fact}，缺完整 speeddata，"
                          "v_ori (deg/s)、v_leax (mm/s)、v_reax (deg/s) 待確認")
