"""Synthetic INFORM inputs only; no company point data.

Syntax references (accessed 2026-12-08):
https://knowledge.motoman.com/hc/en-us/articles/21577951275031-INFORM-Header-Fields
https://knowledge.motoman.com/hc/en-us/articles/4408792981015-MotoSim-Inform-Commands-and-Syntax
https://knowledge.motoman.com/hc/en-us/articles/4407425435927-YRC1000-INFORM-LANGUAGE

MVP: RB1, BASE, RECTAN with six Cartesian components, 24-field RCONF,
tool 0..63, Cxxxxx references, MOVJ VJ=percent, explicit MOVL V units, TIMER seconds.
Native RCONF/frame/tool/blending remain unmapped, blocking motion export.
All unsupported syntax raises ValueError with its source line; no partial IR
is returned. Missing trailing structure is diagnosed at EOF + 1.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from brands.yaskawa.parser import YaskawaParser
from core.converter import Converter
from core.ir import BlendMode, CommentAction, MotionType, MoveAction, WaitTimeAction
from core.registry import BrandRegistry

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = (ROOT / "tests/fixtures/yaskawa/base_cartesian.JBI").read_text(encoding="utf-8")


def test_parse_order_units_and_references():
    p = YaskawaParser().parse(SAMPLE, "fallback", source_v_unit="mm/s")
    assert p.name == "SYNTHETIC" and p.source_brand == "YASKAWA"
    assert [type(a) for a in p.actions] == [CommentAction, MoveAction, WaitTimeAction, MoveAction, MoveAction]
    j, wait, linear, again = p.actions[1:]
    assert j.motion_type == MotionType.JOINT
    assert j.velocity_percent == 25 and j.velocity is None
    assert linear.motion_type == MotionType.LINEAR
    assert linear.velocity == 50 and linear.velocity_percent is None
    assert wait.duration == 1000
    assert j.target is again.target is p.positions["C00000"]
    assert linear.target is p.positions["C00001"]
    assert (j.target.cartesian.x, j.target.cartesian.rx, j.target.cartesian.rz) == (100, 180, -90)
    assert j.target.joint is None
    assert j.source_line == 20 and j.source_text == "MOVJ C00000 VJ=25.00"
    info = json.loads(p.metadata["yaskawa.points"])
    assert info["C00000"]["tool"] == "2" and info["C00001"]["tool"] == "3"
    assert info["C00000"]["rconf"].startswith("1,0")
    assert info["C00001"]["rconf"].startswith("0,1")
    assert info["C00000"]["postype"] == p.metadata["yaskawa.frame"] == "BASE"
    assert info["C00000"]["source_line"] == 9
    assert p.metadata["yaskawa.group1"] == "RB1"
    assert p.metadata["yaskawa.source"] == SAMPLE
    assert j.source_context.configuration == info["C00000"]["rconf"]
    assert j.source_context.coordinate_system == "BASE"
    assert j.source_context.representation == "RECTAN"
    assert j.source_context.blend is None and j.blend_mode == BlendMode.UNKNOWN


@pytest.mark.parametrize("old,new", [
    ("MOVJ C00000 VJ=25.00", "MOVJ C00009 VJ=25.00"),
    ("C00001=", "C00000="),
    ("///POSTYPE BASE", "///POSTYPE PULSE"),
    ("///RECTAN", "///PULSE"),
    ("///POSTYPE BASE", "///POSTYPE USER"),
    ("///POSTYPE BASE", "///POSTYPE ROBOT"),
    ("///GROUP1 RB1", "///GROUP1 RB1,BS1"),
    ("///GROUP1 RB1", "///GROUP1 RB2"),
    ("///GROUP1 RB1", "///GROUP1 RB1\n///GROUP2 RB2"),
    ("///FRAME BASE", "///FRAME USER 1"),
    ("///NPOS 2,0,0,0,0,0", "///NPOS 2,0,1,0,0,0"),
    ("///NPOS 2,0,0,0,0,0", "///NPOS 3,0,0,0,0,0"),
    ("///TOOL 2", "///TOOL 64"),
    ("C00001=", "EC00001="),
    ("100.000,20.000,300.000,180.0000,0.0000,-90.0000", "1,2,3,4,5,6,7"),
    ("MOVJ C00000 VJ=25.00", "MOVJ C00000 V=25.00"),
    ("MOVL C00001 V=50.0", "MOVL C00001 VJ=50.0"),
    ("MOVJ C00000 VJ=25.00", "MOVJ C00000 VJ=101"),
    ("MOVJ C00000 VJ=25.00", "MOVJ C00000 VJ=0"),
    ("MOVL C00001 V=50.0", "MOVL C00001 V=-1"),
    ("MOVL C00001 V=50.0", "MOVL C00001 V=NaN"),
    ("MOVL C00001 V=50.0", "MOVL C00001 V=50 PL=9"),
    ("MOVL C00001 V=50.0", "MOVC C00001 V=50"),
    ("MOVL C00001 V=50.0", "MOVL P0001 V=50"),
    ("MOVL C00001 V=50.0", "MOVL C00001 V=50 ACC=20"),
    ("TIMER T=1.00", "TIMER T=-1"),
    ("TIMER T=1.00", "TIMER T=B000"),
    ("TIMER T=1.00", "TIMER T=1 IF IN#(1)=ON"),
    ("TIMER T=1.00", "DOUT IN#(1) ON"),
    ("TIMER T=1.00", "CALL JOB:OTHER"),
    ("END", "END\nTIMER T=1"),
])
def test_rejects_with_exact_line(old, new):
    text = SAMPLE.replace(old, new)
    # Duplicate point is diagnosed at the second definition, not the first.
    expected_line = text[:text.index(new)].count("\n") + 1
    if old == "C00001=":
        expected_line = 12
    if "\n" in new:
        expected_line += 1
    with pytest.raises(ValueError, match=rf"YASKAWA line {expected_line}:"):
        YaskawaParser().parse(text)


@pytest.mark.parametrize("header", ["///TOOL 2", "///POSTYPE BASE", "///RECTAN", "///RCONF 1,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0"])
def test_missing_point_context(header):
    with pytest.raises(ValueError, match="line 8:.*requires"):
        YaskawaParser().parse(SAMPLE.replace(header + "\n", ""))


@pytest.mark.parametrize("header", ["/JOB", "//NAME SYNTHETIC", "//POS", "//INST", "///NPOS 2,0,0,0,0,0", "///FRAME BASE", "///GROUP1 RB1", "NOP", "END"])
def test_missing_structure(header):
    with pytest.raises(ValueError, match=r"YASKAWA line \d+:"):
        YaskawaParser().parse(SAMPLE.replace(header + "\n", ""))


@pytest.mark.parametrize("seconds,ms", [("0", 0), ("0.001", 1), ("1.25", 1250), ("60", 60000)])
def test_timer_units(seconds, ms):
    p = YaskawaParser().parse(SAMPLE.replace("T=1.00", f"T={seconds}"))
    assert p.actions[2].duration == ms


def test_registration_and_output_guards():
    r = BrandRegistry()
    r.load_all()
    brand = r.get("yaskawa")
    assert brand is not None and brand.emitter is not None
    assert r.detect_brand_by_extension("SYNTHETIC.JBI") == "YASKAWA"
    # Other parsers use broad heuristics; ensure /JOB wins detection.
    assert r.detect_brand(SAMPLE) == "YASKAWA"
    out = Converter(r).convert("DELAY 1000", "RUBY", "YASKAWA").target_script
    assert YaskawaParser().parse(out).actions[0].duration == 1000
    assert "TIMER T=1" in out
    with pytest.raises(ValueError, match="mapped target teaching points"):
        Converter(r).convert("MOVE_JOINT P1", "RUBY", "YASKAWA")
    with pytest.raises(ValueError, match="目標教點／座標轉換"):
        Converter(r).convert(SAMPLE, "YASKAWA", "FANUC")
    result = subprocess.run([sys.executable, "-X", "utf8", "cli.py", "brands"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0 and "YASKAWA" in result.stdout and "TIMER and comments" in result.stdout


@pytest.mark.parametrize("prefix,newline", [("", "\n"), ("\ufeff", "\r\n")])
def test_bom_crlf(prefix, newline):
    text = prefix + SAMPLE.replace("\n", newline)
    assert YaskawaParser().can_parse(text)
    assert YaskawaParser().parse(text).actions[2].duration == 1000


def test_existing_iruby_semantics_remain_registered():
    from core.ir import SetLogicalOutputAction

    r = BrandRegistry()
    r.load_all()
    p = r.get("RUBY").parser.parse("MOVE_JOINT P1\nSET O1=ON\nMOVE_CIRCLE P2 P3 THETA=120 CONT=20")
    assert p.actions[0].motion_type == MotionType.JOINT
    assert isinstance(p.actions[1], SetLogicalOutputAction)
    assert p.actions[1].signal == "O1" and p.actions[1].value is True
    assert p.actions[2].source_motion_params == {"THETA": "120", "CONT": "20"}
