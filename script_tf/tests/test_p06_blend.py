"""Native termination evidence and cross-brand draft safety."""
from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.converter import Converter
from core.registry import BrandRegistry
from core.ir import (MoveAction, BlendMode, SetIOAction, WaitIOAction,
                     SetNamedDigitalOutputAction, WaitNamedDigitalInputAction)

EXT = dict(ABB="mod", FANUC="LS", KUKA="src", YASKAWA="JBI")
F, C, U = BlendMode.FINE, BlendMode.CONTINUOUS, BlendMode.UNKNOWN


@pytest.fixture(scope="module")
def cv():
    reg = BrandRegistry()
    reg.load_all()
    return Converter(reg)


def read(s, job):
    path = next((ROOT / "tests/fixtures/robodk").glob(f"{s}_*/{job}.{EXT[s]}"))
    return path.read_text("utf8"), (dict(dat_text=path.with_suffix(".dat").read_text("utf8")) if s=="KUKA" else {})


def actions(cv, s, job, old="", new=""):
    script, opts = read(s, job)
    assert old in script
    return cv.registry.get(s).parser.parse(script.replace(old,new,1), **opts).actions


def second(*args):
    return [a for a in actions(*args) if isinstance(a,MoveAction)][1]


@pytest.mark.parametrize("target,bad", [("KUKA","C_DIS"), ("ABB",",fine,"), ("YASKAWA","PL=0")])
def test_core_no_guess(cv,target,bad):
    text,_ = read("FANUC","P06_BLEND")
    r = cv.convert(text,"FANUC",target)
    assert bad not in r.target_script
    assert r.is_preview and not r.success
    assert "CNT25" in r.report() and "待映射" in r.report()


@pytest.mark.parametrize("term,mode",[("FINE",F),("CNT0",C),("CNT25",C),("CNT100",C),("CNT101",U)])
def test_cnt(cv,term,mode):
    a = second(cv,"FANUC","P06_BLEND","CNT25",term)
    assert a.blend_mode == mode and a.blend_radius is None
    assert a.termination.raw == term and a.termination.line == 34


ZONE = "[FALSE,25.0,37.5,37.5,3.8,37.5,3.8]"


@pytest.mark.parametrize("term,mode",[(ZONE,C),(ZONE.replace("FALSE","TRUE"),F),("z0",C),
                                    ("z25",U),("unknown",U),("[FALSE,1]",U),("fine",F)])
def test_zone(cv,term,mode):
    a = second(cv,"ABB","P06_BLEND",ZONE,term)
    assert a.blend_mode == mode and a.termination.raw == term
    if term==ZONE:
        assert [p.unit for p in a.termination.parameters]==["bool","mm","mm","mm","deg","mm","deg"]
        assert a.termination.line == 27


def test_named(cv):
    code,_ = read("ABB","P06_BLEND")
    code = code.replace(ZONE,"myZone").replace("! Define customized variables here","CONST zonedata myZone := "+ZONE+";")
    a = next(a for a in cv.registry.get("ABB").parser.parse(code).actions if a.source_line==27)
    assert a.termination.raw=="myZone" and a.blend_mode==C
    assert a.termination.parameters[1].value=="25.0"


@pytest.mark.parametrize("level",range(9))
def test_pl(cv,level):
    a = second(cv,"YASKAWA","P06_BLE","PL=8",f"PL={level}")
    assert a.blend_mode == (F if level==0 else C)
    assert a.termination.raw==f"PL={level}" and a.termination.line==32


def test_omitted(cv):
    a = second(cv,"YASKAWA","P06")
    assert a.blend_mode==U and a.termination.raw is None


@pytest.mark.parametrize("job,dist",[("P06","1.000"),("P06_BLEND","25.000")])
def test_apo(cv,job,dist):
    moves=[a for a in actions(cv,"KUKA",job) if isinstance(a,MoveAction)]
    assert [a.termination.raw for a in moves]==["C_PTP","C_DIS","C_DIS","C_PTP"]
    assert all(a.blend_mode==C for a in moves)
    params = moves[1].termination.parameters
    assert any(p.name.endswith("APO_DIST") and p.value==dist and p.line==13 for p in params)
    if job=="P06_BLEND":
        assert any(p.name=="$APO.CDIS" and p.unit=="mm" and p.line==53 for p in params)


@pytest.mark.parametrize("s",EXT)
def test_sequence(cv,s):
    group=[a for a in actions(cv,s,"P10") if isinstance(a,(MoveAction,SetIOAction,WaitIOAction,
                                                             SetNamedDigitalOutputAction,WaitNamedDigitalInputAction))]
    assert [i for i,a in enumerate(group) if not isinstance(a,MoveAction)]==[4,5,9]
    assert all(a.termination.line==a.source_line for a in group if isinstance(a,MoveAction))
    arc=[a for a in actions(cv,s,"P09") if isinstance(a,MoveAction)][-1]
    assert arc.termination.line=={"ABB":28,"KUKA":65,"FANUC":38,"YASKAWA":35}[s]
    assert arc.blend_mode=={"ABB":C,"KUKA":C,"FANUC":F,"YASKAWA":U}[s]


def test_arc_different_levels_never_collapsed(cv):
    text,opts=read("YASKAWA","P09")
    text=text.replace("C00003 V=100.0","C00003 V=100.0 PL=8").replace("C00004 V=100.0","C00004 V=100.0 PL=0")
    arc=[a for a in cv.registry.get("YASKAWA").parser.parse(text,**opts).actions if isinstance(a,MoveAction)][-1]
    assert arc.blend_mode==U
    assert [(p.line,p.value) for p in arc.termination.parameters]==[(35,"未指定"),(36,"8"),(37,"0")]
    d=cv.code_preview(text,"YASKAWA","ABB")
    assert "PL=8" in d.report() and "PL=0" in d.report() and "MoveC " in d.code and ",fine," not in d.code


def test_apo_evidence(cv):
    moves=[a for a in actions(cv,"KUKA","P06_BLEND") if isinstance(a,MoveAction)]
    assert not any(p.origin=="SRC" for p in moves[0].termination.parameters)
    assert any((p.name,p.unit,p.line)==("$APO.CPTP","%",52) for p in moves[-1].termination.parameters)
    assert any(p.name.endswith(".APO_DIST") and p.value=="1.000" for p in moves[2].termination.parameters)


def test_mutable_zone_is_not_a_constant(cv):
    code,_ = read("ABB","P06_BLEND")
    code = code.replace(ZONE,"myZone").replace("! Define customized variables here","VAR zonedata myZone := "+ZONE+";")
    a = next(a for a in cv.registry.get("ABB").parser.parse(code).actions if a.source_line==27)
    assert a.termination.raw=="myZone" and a.blend_mode==U
    assert "myZone（未知）" in cv.code_preview(code,"ABB","FANUC").code


def test_pl_zero_no_target_default(cv):
    text,_=read("YASKAWA","P06")
    text=text.replace("VJ=50.00","VJ=50.00 PL=0",1)
    d=cv.code_preview(text,"YASKAWA","FANUC")
    assert "PL=0" in d.code and "FINE" not in d.code and "精確定位意圖" in d.report()


def test_local_constant_cannot_leak_to_another_routine(cv):
    text = f"PROC other()\nCONST zonedata path := {ZONE};\nENDPROC\nPROC main()\nMoveL p1,v100,path,tool0;\nENDPROC"
    a = next(a for a in cv.registry.get("ABB").parser.parse(text).actions if isinstance(a,MoveAction))
    assert a.blend_mode == U and a.termination.raw == "path"
