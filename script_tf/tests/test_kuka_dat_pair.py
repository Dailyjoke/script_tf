"""Named KSS 8.6 SRC/DAT links in the RoboDK KRC4 DAT output subset."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.converter import Converter
from core.ir import MoveAction, RawAction, TeachingType, WaitTimeAction
from core.registry import BrandRegistry

BASE = ROOT / "tests/fixtures/robodk/KUKA_KR10_R1420"


def pair(name):
    return tuple((BASE / (name + ext)).read_text(encoding="utf8") for ext in (".src", ".dat"))


SRC, DAT = pair("P05")


@pytest.fixture(scope="module")
def cv():
    registry = BrandRegistry()
    registry.load_all()
    return Converter(registry)


def parse(cv, src=SRC, dat=DAT):
    return cv.registry.get("KUKA").parser.parse(src, dat_text=dat)


def moves(program):
    return [a for a in program.actions if isinstance(a, MoveAction)]


def test_p03_original(cv):
    src, dat = pair("KR-10-R1420_P03")
    p = parse(cv, src, dat)
    assert p.metadata["kuka_dat"] == "P1"
    assert [a.source_line for a in p.actions if isinstance(a, (MoveAction, WaitTimeAction))] == [50,57,65,73,75,81]
    assert [a.duration for a in p.actions if isinstance(a, WaitTimeAction)] == [500]
    assert [a.target.name for a in moves(p)] == ["XP1","XP2","XP3","XP4","XP5"]
    assert [a.target.teaching_type for a in moves(p)] == [TeachingType.AXIS]*2 + [TeachingType.POSE]*2 + [TeachingType.AXIS]
    assert [a.velocity_percent for a in moves(p)] == [100,100,None,None,100]
    assert [a.velocity for a in moves(p)] == [None,None,100,500,None]
    assert p.positions["XP2"].joint.joints[1] == -66.7534
    assert p.positions["XP3"].cartesian.x == 932.465


def test_p04_axis_act_and_waits(cv):
    p = parse(cv, *pair("P04"))
    assert not p.positions and not moves(p)
    assert [(a.source_line,a.duration) for a in p.actions if isinstance(a, WaitTimeAction)] == [
        (45,500),(46,1000),(47,2000)]
    assert any(a.source_line == 36 and "$AXIS_ACT" in a.warning for a in p.warnings)


def test_p05_provenance(cv):
    p = parse(cv)
    assert [a.velocity for a in moves(p)] == [None,None,100,250,500]
    a = moves(p)[3]
    assert a.source_line == 73 and a.source_text == "LIN XP4 C_DIS"
    ctx = a.source_context
    assert (ctx.tool, ctx.frame, ctx.motion_data, ctx.blend) == ("1","1","LCPDAT4","C_DIS")
    assert ctx.representation == "E6POS" and "0.25000" in ctx.speed_text
    assert moves(p)[0].source_context.blend == "C_PTP"
    assert all(a.blend_radius is None for a in moves(p))


def test_links_ignore_order_suffix_and_fold(cv):
    lines = DAT.rstrip().splitlines()
    dat = "\n".join(lines[:7]+list(reversed(lines[7:-1]))+lines[-1:])
    dat = dat.replace("FP3=", "Gripper=").replace("LCPDAT3=", "RunSlow=").replace("XP3=", "Pick=")
    src = SRC.replace("=FP3", "=GRIPPER").replace("=LCPDAT3", "=runslow").replace("LIN XP3", "LIN Pick")
    src = src.replace("Vel=0.100", "Vel=9.999").replace("FDAT_ACT=GRIPPER",";noise\nFDAT_ACT=GRIPPER")
    m = moves(parse(cv, src, dat))[2]
    assert m.target.name == "Pick" and m.velocity == 100
    assert m.source_context.motion_data.upper() == "RUNSLOW"


@pytest.mark.parametrize("bad,why", [
    (DAT.replace("DEFDAT  P05","DEFDAT  Other"),"DEFDAT"),
    (DAT.replace("ENDDAT",""),"ENDDAT"),
    (DAT.replace("ENDDAT","DECL E6AXIS xp3={A1 5}\nENDDAT"),"XP3"),
    (DAT.replace("ENDDAT",DAT.splitlines()[15]+"\nENDDAT"),"LCPDAT3"),
    (DAT.replace("X 932.465","X 932.465,X 111"),"DAT"),
])
def test_invalid_file_or_ambiguous_declarations(cv,bad,why):
    with pytest.raises(ValueError,match=why):
        parse(cv, dat=bad)


@pytest.mark.parametrize("original,change,reason", [
    ("E6POS XP3=", "E6POS Other=", "XP3"),
    ("E6POS XP3=", "E6AXIS XP3=", "E6POS"),
    ("FDAT FP3=", "FDAT Other=", "FP3"),
    ("LDAT LCPDAT3=", "PDAT LCPDAT3=", "LDAT"),
    ("X 932.465,", "", "X"),
])
def test_bad_reference_is_local(cv, original, change, reason):
    p = parse(cv, dat=DAT.replace(original,change,1))
    assert any(a.source_line==65 and reason in a.warning for a in p.warnings)
    assert [a.source_line for a in moves(p)] == [50,57,73,81]


@pytest.mark.parametrize("src,dat", [
    (SRC.replace("$VEL.CP = 0.10000", "$VEL.CP = runtime"), DAT),
    (SRC.replace("$VEL.CP = 0.10000", ""), DAT),
    (SRC.replace("#CP_PARAMS,0.100", "#CP_PARAMS,0.300"), DAT),
    (SRC, DAT.replace("VEL 0.10000", "VEL 0.20000")),
    (SRC, DAT.replace("VEL 0.10000", "VEL unknown")),
])
def test_speed_unconfirmed(cv, src, dat):
    a = moves(parse(cv,src,dat))[2]
    assert a.target.name == "XP3" and a.velocity is None
    assert "速度待確認" in a.source_context.speed_text
    assert "速度待確認" in cv.code_preview(src,"KUKA","ABB",dat_text=dat).report()


def test_no_stale_binding(cv):
    p = parse(cv, SRC.replace("FDAT_ACT=FP4",""))
    assert any(a.source_line == 73 and "FDAT" in a.warning for a in p.warnings)


def test_single_file_no_leak(cv):
    parse(cv)
    p = cv.registry.get("KUKA").parser.parse(SRC)
    assert not moves(p)
    assert any(a.source_line==65 and ".DAT" in a.warning for a in p.warnings)


@pytest.mark.parametrize("target", ["ABB","FANUC","YASKAWA"])
def test_draft_and_strict_guard(cv,target):
    d = cv.code_preview(SRC,"KUKA",target,dat_text=DAT)
    assert all("<點:XP%d>" % i in d.code for i in range(1,6))
    report = d.report()
    for text in ("DAT L14","FP3","LCPDAT3","100 mm/s","250 mm/s","500 mm/s","C_DIS","C_PTP"):
        assert text in report
    assert "尚缺 .DAT" not in report and "缺少 .DAT" not in report
    with pytest.raises(ValueError,match="目標教點") as err:
        cv.convert(SRC,"KUKA",target,dat_text=DAT)
    assert "缺少 .DAT" not in str(err.value)
    assert cv.convert(SRC,"KUKA","KUKA",dat_text=DAT).target_script == SRC


def test_p04_strict_preview_has_no_false_missing_dat(cv):
    src, dat = pair("P04")
    result = cv.convert(src, "KUKA", "FANUC", dat_text=dat)
    assert result.is_preview and not result.success
    assert "缺少 .DAT" not in result.report()
    assert "$AXIS_ACT" in result.report()


def test_repeated_point_uses_new_settings(cv):
    p = parse(cv,SRC.replace("LIN XP4", "LIN XP3"))
    first, second = moves(p)[2:4]
    assert first.target == second.target
    assert first.velocity == 100 and second.velocity == 250
    assert second.source_context.motion_data == "LCPDAT4"


def test_nonmatching_activation_is_not_a_speed_source(cv):
    src = SRC.replace("BAS(#CP_PARAMS,0.100)", "BAS(#CP_PARAMS,0.100)\nLDAT_ACT=LCPDAT5")
    p = parse(cv,src)
    assert any(a.source_line == 66 and "LDAT" in a.warning for a in p.warnings)


def test_partial_source_error_in_strict_diagnostics(cv):
    bad = DAT.replace("FP3=", "Missing=")
    with pytest.raises(ValueError) as err:
        cv.convert(SRC,"KUKA","ABB",dat_text=bad)
    assert "L65" in str(err.value) and "FP3" in str(err.value)


def test_joint_speed_conflict_never_becomes_linear(cv):
    move = moves(parse(cv,SRC.replace("PTP_PARAMS,100","PTP_PARAMS,25")))[0]
    assert move.velocity is move.velocity_percent is None
    assert "速度待確認" in move.source_context.speed_text


def test_ptp_may_use_cartesian_endpoint(cv):
    p = parse(cv, SRC.replace("PTP XP1", "PTP XP3"))
    move = moves(p)[0]
    assert move.target.teaching_type == TeachingType.POSE
    assert move.velocity is None and move.velocity_percent == 100
