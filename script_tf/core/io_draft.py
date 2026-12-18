"""Explicit, per-preview digital wiring. No inference or deployment authority."""
import re
from core.ir import IODirection


def resolve_io(table, source, target, signal, output):
    """(source, direction, native signal, target) -> (direction, target name/index)."""
    direction = IODirection.OUTPUT if output else IODirection.INPUT
    key = source, direction, signal, target
    if table is None or key not in table:
        return None, "缺少目標 I/O 對照"
    entry = table[key]
    if not isinstance(entry, tuple) or len(entry) != 2 or entry[0] is not direction:
        return None, "I/O 方向衝突或對照格式無效"
    address = entry[1]
    if target == "ABB":
        valid = isinstance(address, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", address)
        # ABB names have no syntactic DI/DO distinction.
        if valid and any(k[3] == target and k[1] is not direction and isinstance(v, tuple)
                         and len(v)==2 and v[0] is k[1] and str(v[1]).casefold()==address.casefold()
                         for k,v in table.items() if isinstance(k, tuple) and len(k)==4):
            return None, "I/O 方向衝突，同名 ABB 訊號不可兼作輸入與輸出"
    else:
        valid = target in {"KUKA","FANUC","YASKAWA"} and type(address) is int and address > 0
    if not valid:
        return None, "目標 I/O 名稱或索引無效"
    return str(address), "已指定 I/O 對照，工作站接線與時序仍待驗證"
