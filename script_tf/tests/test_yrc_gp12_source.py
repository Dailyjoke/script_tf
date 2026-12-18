"""YRC1000 GP12 offline compatibility. No pulse calibration or target mapping."""
import json
import math
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.converter import Converter, ConversionBlocked
from core.ir import MoveAction, WaitTimeAction, RawAction
from core.registry import BrandRegistry

BASE = ROOT / "tests/fixtures/robodk/YASKAWA_GP12"
P03 = "CARTESIAN/GP12_P03_CARTESIAN"


def sample(name):
    raw = (BASE / (name+".JBI")).read_bytes()
    encoding = "cp932" if name == "P08_2CA" else "utf8"
    text = raw.decode(encoding)
    assert text.encode(encoding) == raw
    return text


@pytest.fixture(scope="module")
def cv():
    registry = BrandRegistry()
    registry.load_all()
    return Converter(registry)


def parse(cv, text, unit=None):
    return cv.registry.get("YASKAWA").parser.parse(text,source_v_unit=unit)


def points(job):
    return json.loads(job.metadata["yaskawa.points"])


def moves(job):
    return [a for a in job.actions if isinstance(a, MoveAction)]


def test_p03_switches(cv):
    text = sample(P03)
    job = parse(cv,text)
    items = [a for a in job.actions if isinstance(a,(MoveAction,WaitTimeAction))]
    assert [a.source_line for a in items] == [32,33,34,35,36,37]
    assert items[4].duration == 500
    table = points(job)
    assert [p["format"] for p in table.values()] == ["PULSE","PULSE","RECTAN","RECTAN","PULSE"]
    assert [p["source_line"] for p in table.values()] == [8,9,14,15,18]
    assert all(p["frame"] is None and p["tool"]=="9" for p in table.values())
    assert table["C00001"]["values"] == [52,60,12,3,-40,-54]
    assert table["C00003"]["source_text"] == text.splitlines()[14]
    assert table["C00004"]["rconf"] is None
    assert table["C00002"]["rconf"] == "1,0,0,0,0,0,0,0"
    assert table["C00002"]["header_lines"]["rconf"] == 13
    assert all(job.positions[n].joint is job.positions[n].cartesian is None
               for n in ("C00000","C00001","C00004"))
    assert [a.velocity_percent for a in moves(job)] == [50,50,None,None,50]
    assert all(a.velocity is None for a in moves(job))


def test_comm_and_timers(cv):
    job = parse(cv,sample("P04"))
    assert job.metadata["yaskawa.comm"] == "Generated using RoboDK"
    assert job.metadata["yaskawa.attr"] == "SC,RW,RJ"
    assert "yaskawa.frame" not in job.metadata
    assert [(a.source_line,a.duration) for a in job.actions if isinstance(a,WaitTimeAction)] == [
        (18,500),(19,1000),(20,2000)]


@pytest.mark.parametrize("target",["FANUC","KUKA","ABB"])
@pytest.mark.parametrize("unit,expected",[(None,[None]*3),("mm/s",[100,250,500]),("cm/min",[100/6,250/6,500/6])])
def test_p05_units_and_block(cv,target,unit,expected):
    text = sample("P05")
    m = moves(parse(cv,text,unit))
    assert [a.source_line for a in m] == [30,31,32,33,34]
    assert [a.velocity for a in m] == [None,None,*expected]
    assert [a.source_context.speed_text for a in m] == ["VJ=50.00","VJ=50.00","V=100.0","V=250.0","V=500.0"]
    report = cv.code_preview(text,"YASKAWA",target,source_v_unit=unit).report()
    assert ("速度單位待確認" in report) == (unit is None)
    for marker in ["PULSE","FRAME 未指定","RCONF","C00000","L8","脈波","TOOL 9"]:
        assert marker in report
    with pytest.raises(ConversionBlocked):
        cv.convert(text,"YASKAWA",target,source_v_unit=unit)


def test_p08_baseline_and_mixed(cv):
    mixed = points(parse(cv,sample("P08")))
    org = points(parse(cv,sample("P08_ORG")))
    assert org["C00000"]["values"][:3] == [778.327,0,309.991]
    assert mixed["C00000"]["format"] == "PULSE" and org["C00000"]["format"] == "RECTAN"
    assert mixed["C00001"]["values"] == org["C00001"]["values"]
    assert mixed["C00000"]["tool"] == org["C00000"]["tool"] == "1"


@pytest.mark.parametrize("name,slot",[("P08_CAR","1"),("P08_2CA","9")])
def test_roundtrip_requires_original(cv,name,slot):
    org = points(parse(cv,sample("P08_ORG")))
    other = points(parse(cv,sample(name)))
    assert other["C00000"]["tool"] == other["C00001"]["tool"] == slot
    for key in org:
        assert org[key]["format"] == other[key]["format"] == "RECTAN"
        assert org[key]["postype"] == other[key]["postype"] == "BASE"
    delta = [a-b for a,b in zip(other["C00000"]["values"][:3],org["C00000"]["values"][:3])]
    assert delta == pytest.approx([14.150,997.932,-644.418])
    assert math.hypot(*delta) == pytest.approx(1188,abs=0.001)
    assert other["C00001"]["values"] == org["C00001"]["values"]
    assert "1188" not in cv.code_preview(sample(name),"YASKAWA","ABB").report()


def test_settool_write_is_diagnosed_only(cv):
    text = sample("P08_2CA")
    job = parse(cv,text)
    assert [a.source_line for a in job.warnings] == list(range(36,43))
    assert [a.source_line for a in moves(job)] == [43,44]
    assert job.warnings[-1].source_text == "SETTOOL TL#(9) P00095"
    assert "槽位" in job.warnings[-1].warning
    preview = cv.code_preview(text,"YASKAWA","FANUC")
    for s in ["L42","SETTOOL TL#(9) P00095","槽位","SETE P00095 (3) 200000","TOOL 9"]:
        assert s in preview.report() and s in cv.preview(text,"YASKAWA","FANUC").report()
    assert "SETTOOL" not in preview.code and "200000" not in preview.code
    with pytest.raises(ConversionBlocked):
        cv.convert(text,"YASKAWA","ABB")


def test_pulse_linear_stays_pulse(cv):
    text = sample("PULSE/GP12_P03_PULSE")
    job = parse(cv,text,"mm/s")
    assert moves(job)[2].target.cartesian is None
    assert moves(job)[2].velocity == 100
    assert all(p["format"]=="PULSE" for p in points(job).values())


@pytest.mark.parametrize("old,new",[
    ("52,60,12,3,-40,-54","52.5,60,12,3,-40,-54"),
    ("///PULSE","///RECTAN"),
    ("///RECTAN","///PULSE"),
    ("///RCONF 1,0,0,0,0,0,0,0","///RCONF 1,0,0,0,0,0,0"),
    ("///ATTR SC,RW,RJ","///ATTR SC,RW,UNKNOWN"),
    ("///COMM Generated using RoboDK","///COMM "+"X"*33),
    ("///GROUP1 RB1","///GROUP1 RB2"),
    ("MOVL C00002 V=100.0","MOVL C00002 V=100.0 ACC=50"),
])
def test_invalid_sections_remain_rejected(cv,old,new):
    with pytest.raises(ValueError,match="YASKAWA line"):
        parse(cv,sample(P03).replace(old,new,1))
