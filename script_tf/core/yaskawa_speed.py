"""Per-file INFORM V units. No controller or pendant setting is inferred."""
from decimal import Decimal


def validate_v_unit(unit):
    if unit not in (None, "mm/s", "cm/min"):
        raise ValueError("Yaskawa V 單位只接受 mm/s、cm/min 或 None（速度單位待確認）")


def source_mm_s(value, unit):
    if unit is None:
        return None
    return value / 6 if unit == "cm/min" else value


def target_v(mm_s, unit):
    """Return a draft token, never a native export instruction."""
    if unit is None or mm_s is None:
        return "<速度>"
    value = Decimal(str(mm_s))
    if not value.is_finite() or value <= 0:
        return "<速度>"
    if unit == "cm/min":
        value *= 6
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text + ".0" if unit == "mm/s" and "." not in text else text


def target_note(unit):
    if unit is None:
        return "目標 V 速度單位待確認"
    return f"目標 V 指定為 {unit}，仍須核對控制器與檔案設定"
