from pathlib import Path
import shutil

import pytest

from core import robo_programmer_diagnostics as rp
from ui import app as ui


def test_missing_dependency_is_not_reported_as_pass(monkeypatch):
    monkeypatch.setattr(rp.shutil, "which", lambda _: None)
    assert "未執行" in rp.diagnostic_report("/MN")


def test_fanuc_check_passes_visible_editor_text_and_preserves_base_controls(monkeypatch):
    calls = []
    monkeypatch.setattr(ui, "robo_programmer_report", lambda s: calls.append(s) or "Vendor report")
    monkeypatch.setattr(ui, "check_target_for_ui", lambda c, b: ("Base", 1, 2, 3, 4, 5))
    code = "/MN\n  1: WAIT 1(sec) ;\n"
    assert ui.check_target_with_diagnostics(code, "fanuc") == ("Base\n\nVendor report", 1, 2, 3, 4, 5)
    assert ui.check_target_with_diagnostics(code, "ABB") == ("Base", 1, 2, 3, 4, 5)
    assert ui.check_target_with_diagnostics("", "FANUC") == ("Base", 1, 2, 3, 4, 5)
    assert calls == [code]


@pytest.mark.skipif(not rp.APP_JS.is_file() or not shutil.which("node"), reason="requires local Robo Programmer and Node.js")
def test_installed_vendor_checks_current_sample_and_bad_joint_speed():
    path = Path(__file__).resolve().parents[2] / "examples" / "FANUC" / "fanuc_sample_mixed_pos.ls"
    before = path.read_bytes()
    code = before.decode("utf-8-sig")
    assert "No issues found" in rp.diagnostic_report(code)
    broken = code.replace("50% FINE", "50 FINE", 1)
    assert broken != code
    report = rp.diagnostic_report(broken)
    assert "Joint speed missing %" in report
    assert "L33" in report
    assert "未執行" not in report
    assert path.read_bytes() == before
