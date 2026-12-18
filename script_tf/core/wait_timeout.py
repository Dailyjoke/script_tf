"""Source facts for bounded digital waits. No cross-controller control-flow synthesis."""
from decimal import Decimal
import re

from core.ir import TimedWaitAction
from core.io_draft import resolve_io


def _wait(signal, state, line, raw):
    return TimedWaitAction(source_signal=signal, value=state.upper() in ("ON", "TRUE", "1"),
                           source_line=line, source_text=raw, evidence={line: raw})


def _seconds(w, raw_time, *, inform=False):
    w.unit, w.raw_time, w.timer_line = "s", raw_time, w.source_line
    if not re.fullmatch(r"\d{1,12}(?:\.\d{1,12})?", raw_time) or Decimal(raw_time) <= 0:
        w.issues.append("計時值不是支援的正秒數常數")
        return
    ms = Decimal(raw_time) * 1000
    if inform and (not 10 <= ms <= 655350 or ms % 10):
        w.issues.append("WAIT T= 需在 0.01–655.35 秒且為 0.01 秒的整數倍")
        return
    w.timeout_ms = float(ms)


def yaskawa_wait(code, line, raw, following):
    m = re.fullmatch(r"WAIT\s+(IN#\([1-9]\d*\))\s*=\s*(ON|OFF)\s+T\s*=\s*(.*)", code)
    if not m:
        raise ValueError(f"YASKAWA line {line}: 逾時條件不支援。{raw}")
    w = _wait(m[1], m[2], line, raw)
    _seconds(w, m[3], inform=True)
    w.behavior = "continue"
    w.normal_line = w.timeout_line = following
    return w


def fanuc_wait(rows, line, raw, code):
    m = re.fullmatch(r"WAIT\s+(DI\[\d+\])\s*=\s*(ON|OFF)\s*,?\s*TIMEOUT\s*,?\s*LBL\[(\d+)\]", code, re.I)
    if not m:
        raise ValueError(f"FANUC line {line}: 逾時跳轉語法或標籤缺失。{raw}")
    w = _wait(m[1], m[2], line, raw)
    w.behavior, w.branch_target = "jump", f"LBL[{m[3]}]"
    statements = [(n, text.split("!",1)[0].strip(), original) for n, original, text in rows
                  if not text.startswith("!")]
    before = [row for row in statements if row[0] < line]
    after = [row for row in statements if row[0] > line]
    # Only a direct assignment immediately preceding the wait is unambiguous.
    if before and (v := re.fullmatch(r"\$WAITTMOUT\s*=\s*(.*)", before[-1][1], re.I)):
        w.timer_line, w.raw_time, w.unit = before[-1][0], v[1], "ms"
        w.evidence[w.timer_line] = before[-1][2]
        if re.fullmatch(r"\d{1,10}", v[1]) and 0 < int(v[1]) <= 2147483647:
            w.timeout_ms = int(v[1])
        else:
            w.issues.append("$WAITTMOUT 計時值無效或未支援")
    else:
        w.issues.append("缺少緊鄰的 $WAITTMOUT 設定，不採控制器預設")
    labels = [(n, original) for n, text, original in statements if text.upper() == w.branch_target]
    w.evidence.update(labels)
    if len(labels) != 1:
        w.issues.append("逾時標籤缺失或重複")
    else:
        w.timeout_line = labels[0][0]
    if after:
        w.normal_line = after[0][0]
        w.evidence[w.normal_line] = after[0][2]
        if jump := re.fullmatch(r"JMP\s+(LBL\[\d+\])", after[0][1], re.I):
            destination = jump[1].upper()
            w.jumps[w.normal_line] = destination
            targets = [(n, raw) for n, text, raw in statements if text.upper() == destination]
            if len(targets) == 1:
                w.jump_lines[w.normal_line] = targets[0][0]
                w.evidence.update(targets)
            else:
                w.issues.append("正常路徑 JMP 標籤缺失或重複")
    for n, text, original in after:
        if n == w.timeout_line or re.match(r"(?:JMP|IF|END|LBL)\b", text, re.I):
            break
        w.evidence[n] = original
        if text.upper() == "PAUSE":
            w.issues.append("正常順行會先到 PAUSE，逾時跳轉不可當作正常路徑")
            break
    return w


def abb_wait(code, line, raw):
    m = re.fullmatch(r"WaitDI\s+(\w+)\s*,\s*([01])\s*,?\s*\\MaxTime\s*:=\s*"
                     r"([^\\,;]+?)(?:\s*,?\s*\\TimeFlag\s*:=\s*([A-Za-z_]\w*))?\s*;?", code, re.I)
    if not m:
        raise ValueError(f"ABB line {line}: 逾時參數不支援或缺 MaxTime。{raw}")
    w = _wait(m[1], m[2], line, raw)
    _seconds(w, m[3].strip())
    w.flag = m[4]
    return w


def _statements(script, comment):
    for n, raw in enumerate(script.splitlines(), 1):
        code = raw.split(comment, 1)[0].strip()
        if code:
            yield n, code, raw


def resolve_abb(program, script):
    for w in program.actions:
        if not isinstance(w, TimedWaitAction):
            continue
        # Never borrow a handler from the next routine.
        body = []
        handler = None
        for n, code, raw in _statements(script, "!"):
            if n <= w.source_line:
                continue
            if re.match(r"(?:(?:LOCAL|TASK)\s+)?(?:END)?(?:PROC|TRAP|FUNC|MODULE)\b", code, re.I):
                break
            if re.match(r"ERROR\b", code, re.I):
                handler = n
                w.evidence[n] = raw
                if code.upper() != "ERROR":
                    w.issues.append("ERROR 篩選條件未確認")
                break
            body.append((n, code, raw))
        if body:
            w.normal_line = body[0][0]
            w.evidence[w.normal_line] = body[0][2]
        if w.flag:
            w.behavior, w.timeout_line = "time_flag", w.normal_line
            if body and re.fullmatch(rf"IF\s+{re.escape(w.flag)}\s+THEN", body[0][1], re.I):
                w.branch_target = f"IF {w.flag}"
                if not any(code.upper()=="ENDIF" for _,code,_ in body):
                    w.issues.append("TimeFlag 條件缺 ENDIF")
            else:
                w.issues.append("未確認 TimeFlag 的後續判斷分支")
        elif handler:
            w.behavior, w.timeout_line, w.branch_target = "error_handler", handler, "ERROR"
        else:
            w.behavior = "stop"


def kuka_wait(code, line, raw):
    condition = re.sub(r"^WAIT\s+FOR\s+", "", code, flags=re.I)
    if condition.startswith("(") and condition.endswith(")"):
        condition = condition[1:-1].strip()
    m = re.fullmatch(r"(\$IN\[\d+\])\s*==\s*(TRUE|FALSE)\s+OR\s+(\$TIMER_FLAG\[\d+\])", condition, re.I)
    if not m:
        raise ValueError(f"KUKA line {line}: 逾時複合條件未支援。{raw}")
    w = _wait(m[1], m[2], line, raw)
    w.flag = m[3].upper()
    return w


def resolve_kuka(program, script):
    for w in program.actions:
        if not isinstance(w, TimedWaitAction):
            continue
        rows = list(_statements(script, ";"))
        i = next(i for i,row in enumerate(rows) if row[0] == w.source_line)
        index = re.escape(w.flag.split("_FLAG")[1])
        timer = r"\$TIMER"
        stop = timer + "_STOP" + index
        # Recognize a contiguous stop, optional flag clear, preset, start.
        prior = rows[max(0,i-4):i]
        after = rows[i+1:]
        w.evidence.update((n,raw) for n,_,raw in prior)
        if len(prior)>=2 and (v := re.fullmatch(timer+index+r"\s*=\s*(.+)",prior[-2][1],re.I)):
            w.raw_time, w.unit, w.timer_line = v[1], "ms", prior[-2][0]
            if not re.fullmatch(r"-\d{1,10}",v[1]) or not -2147483648 <= int(v[1]) < 0:
                w.issues.append("TIMER 必須由負整數毫秒起算，不能自動修正")
            elif not (re.fullmatch(stop+r"\s*=\s*FALSE",prior[-1][1],re.I)
                      and re.search(stop+r"=TRUE(?:;"+re.escape(w.flag)+r"=FALSE)?$",
                                    ";".join(re.sub(r"\s+","",row[1]) for row in prior[:-2]),re.I)):
                w.issues.append("同索引計時器停止／啟動順序未確認")
            else:
                w.timeout_ms = -int(v[1])
        else:
            w.issues.append("缺少同索引 TIMER 設定或啟動")
        if after and re.fullmatch(stop+r"\s*=\s*TRUE",after[0][1],re.I):
            w.evidence[after[0][0]]=after[0][2]
            after=after[1:]
        else:
            w.issues.append("等待後未確認同索引計時器停止，旗標可能再變動")
        if not after or not re.fullmatch(r"IF\s+"+re.escape(w.flag)+r"(?:\s*==\s*TRUE)?\s+THEN",after[0][1],re.I):
            w.issues.append("缺少同索引 TIMER_FLAG 的 IF 分支")
            continue
        w.evidence[after[0][0]]=after[0][2]
        for j,(n,code,raw) in enumerate(after[1:],1):
            w.evidence[n]=raw
            if jump := re.fullmatch(r"GOTO\s+([A-Za-z_]\w*)", code, re.I):
                w.jumps[n] = jump[1]
                labels = [(ln, original) for ln, text, original in rows
                          if text.upper() == jump[1].upper() + ":"]
                if len(labels) == 1:
                    w.jump_lines[n] = labels[0][0]
                    w.evidence.update(labels)
                else:
                    w.issues.append("GOTO 標籤缺失或重複")
            if re.match(r"(IF|ELSE|END)\b",code,re.I):
                break
            if code.upper()=="ENDIF":
                if j>1:
                    w.behavior,w.branch_target,w.timeout_line="timer_flag","IF",after[1][0]
                    if len(after)>j+1:
                        w.normal_line=after[j+1][0]
                        w.evidence[w.normal_line] = after[j+1][2]
                    break
                break
        if w.timeout_line is None:
            w.issues.append("TIMER_FLAG 分支為空、未支援或缺 ENDIF")


BEHAVIORS = {
    "jump":"正常順行，逾時跳標籤",
    "stop":"ERR_WAIT_MAXTIME 未處理，停止執行",
    "error_handler":"ERR_WAIT_MAXTIME 進入 ERROR，後續處理未推定",
    "time_flag":"到位旗標 FALSE，逾時旗標 TRUE，續行檢查旗標",
    "continue":"到位與逾時皆續行，無獨立分支",
    "timer_flag":"依 TIMER_FLAG 判斷，旗標真時進入 IF",
    "unresolved":"分支未確認",
}


def guard_timed_waits(program, target, io_map=None):
    """Fail closed before any dedicated draft or emitter can drop the branch."""
    errors = []
    for w in program.actions:
        if not isinstance(w, TimedWaitAction):
            continue
        address, reason = resolve_io(io_map, program.source_brand, target, w.source_signal, False)
        errors.append(f"L{w.source_line} {w.source_text}；逾時等待 {w.source_signal}={w.value}，"
                      f"上限 {w.timeout_ms if w.timeout_ms is not None else '待確認'} ms，"
                      f"原值 {w.raw_time or '未指定'} {w.unit or ''}；{BEHAVIORS[w.behavior]}。"
                      f"正常行 {w.normal_line or '未確認'}，逾時行 {w.timeout_line or '無或未確認'}，"
                      f"目標 {w.branch_target or '無或未確認'}。{target} {address or ''} {reason}")
        errors.extend(w.issues)
        errors.extend(f"L{n} → {name} ({'L'+str(w.jump_lines[n]) if n in w.jump_lines else '未解析'})"
                      for n, name in w.jumps.items())
        errors.extend(f"L{n} {raw}" for n,raw in sorted(w.evidence.items()) if n!=w.source_line)
    if errors:
        raise ValueError("逾時行為及分支未證實等價，阻擋整份跨品牌輸出。\n" + "\n".join(errors))
