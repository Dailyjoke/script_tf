"""Reproducible local-only audit of the five named examples and all 25 UI routes."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.converter import Converter
from core.ir import MoveAction, WaitTimeAction
from core.registry import BrandRegistry
from ui import app as ui

SAMPLES = {"FANUC": "fanuc_sample.ls", "ABB": "abb_sample.mod", "KUKA": "kuka_sample.src",
           "RUBY": "ruby_sample.script", "YASKAWA": "yaskawa_sample.JBI"}


def audit():
    registry = BrandRegistry()
    registry.load_all()
    result = {"sources": {}, "routes": []}
    for source, filename in SAMPLES.items():
        text = (ROOT.parent / "examples" / source / filename).read_text(encoding="utf-8")
        program = registry.get(source).parser.parse(text)
        result["sources"][source] = {
            "file": filename, "actions": dict(Counter(type(a).__name__ for a in program.actions)),
            "waits_ms": [a.duration for a in program.actions if isinstance(a, WaitTimeAction)],
        }
        for target in SAMPLES:
            row = {"source": source, "target": target}
            try:
                native = Converter(registry).convert(text, source, target)
                row["strict"] = "unchanged" if source == target else "preview_required" if native.is_preview else "generated_unverified"
                row["native_warnings"] = len(native.warnings)
                row["zero_motion_speed"] = any(
                    "Vel=0 m/s" in rec.target_text and isinstance(action, MoveAction)
                    and action.velocity not in (0, None)
                    for action, rec in zip(native.ir_program.actions, native.records)
                )
            except ValueError as exc:
                row["strict"] = "blocked"
                row["strict_reason"] = str(exc).splitlines()[0]
            except Exception as exc:
                row["strict"] = "unexpected_exception"
                row["strict_reason"] = f"{type(exc).__name__}: {exc}"
            output, report, status = ui.do_convert(text, source, target)
            row["ui"] = "draft" if "程式碼草稿" in status else "error" if "錯誤" in status else "unchanged" if report == "無修改" else "native"
            row["ui_status"] = status
            row["target_lines"] = output.splitlines()
            row["export_blocked"] = ui._preview_active
            row["report"] = report
            if row["ui"] == "error":
                row["ui_reason"] = report
            result["routes"].append(row)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = audit()
    if args.output:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in result["routes"]:
        print(f"{row['source']:7} -> {row['target']:7}: {row['ui']:22} strict={row['strict']} zero_speed={row.get('zero_motion_speed', False)}")
    print("summary:", dict(Counter(row["ui"] for row in result["routes"])))
