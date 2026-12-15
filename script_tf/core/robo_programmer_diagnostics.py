"""Read-only adapter for the installed Robo Programmer V5.0 single-file Check."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

APP_JS = Path(__file__).resolve().parents[2] / "Robo-Programmer" / "V5.0" / "app.js"
# Pin the reviewed frontend so a vendor update never runs unreviewed JavaScript.
APP_SHA256 = "b315a8eb43390b60da15899efc047acc28727dabc0b4fdbd8de71eca8d5617ed"
FUNCTIONS = (
    "getSection", "getInstructionLogic", "isRemarkedInstructionLine",
    "isTpContinuationLine", "hasFollowingTpContinuationLine",
    "hasValidTpContinuationParent", "analyzeProgram", "lintProgram",
)
MAX_INPUT = 512 * 1024
RUNNER = """
const fs = require('node:fs');
const source = fs.readFileSync(0, 'utf8').replace(/^\\uFEFF/, '');
const {diagnostics} = lintProgram(source);
console.log(JSON.stringify(diagnostics.map(({severity, line, title, message}) =>
  ({severity, line, title, message}))));
"""


def diagnostic_report(source):
    """Return a visibly separate advisory report; never edits or approves code."""
    title = "【Robo Programmer V5.0｜FANUC 單檔靜態診斷】"
    note = "僅供審查，不是 FANUC 原廠編譯，不變更 Script TF 的匯出判定。"
    def unavailable(reason):
        return f"{title}\n未執行：{reason}。仍保留 Script TF 本身的檢查。\n{note}"

    if len(source.encode("utf-8")) > MAX_INPUT:
        return unavailable("程式超過 512 KiB")
    node = shutil.which("node.exe") or shutil.which("node")
    if not node:
        return unavailable("找不到 Node.js")
    try:
        raw = APP_JS.read_bytes()
    except OSError:
        return unavailable("找不到或無法讀取同層 Robo-Programmer 的 app.js")
    if hashlib.sha256(raw).hexdigest() != APP_SHA256:
        return unavailable("Robo Programmer 版本與已驗證的診斷版本不同")
    try:
        vendor = raw.decode("utf-8-sig")
        snippets = [
            re.search(rf"^function {name}\([^\n]*\n[\s\S]*?^\}}\r?$", vendor, re.M)[0]
            for name in FUNCTIONS
        ]
        env = {k: v for k, v in os.environ.items() if k.upper() not in {"NODE_OPTIONS", "NODE_PATH"}}
        result = subprocess.run(
            [node, "--eval", "\n".join(snippets) + "\n" + RUNNER],
            input=source.encode("utf-8"), capture_output=True, check=True, timeout=4,
            env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        findings = json.loads(result.stdout.decode("utf-8"))
        if not isinstance(findings, list) or not findings:
            raise ValueError("missing findings")
        lines = []
        for item in findings[:100]:
            level = {"error": "錯誤", "warning": "警告", "info": "資訊"}[item["severity"]]
            line = int(item["line"])
            lines.append(f"L{line} [{level}] {item['title']}：{item['message']}")
        if len(findings) > 100:
            lines.append(f"僅顯示前 100 項，共 {len(findings)} 項。")
    except (OSError, subprocess.SubprocessError, TypeError, ValueError, KeyError):
        return unavailable("診斷執行失敗或逾時")
    return "\n".join([title, *lines, note])
