"""RW6 §3.75 ABB target candidates only. Synthetic data, no commissioning."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.converter import Converter
from core.ir import MoveAction
from core.registry import BrandRegistry

FIELDS = dict(v_tcp=250, v_ori=30, v_leax=200, v_reax=15)
DECL = "CONST speeddata transferSpeed := [250,30,200,15];"


@pytest.fixture(scope="module")
def cv():
    registry = BrandRegistry()
    registry.load_all()
    return Converter(registry)


def sample(brand):
    suffix = {"FANUC":"LS","KUKA":"src","YASKAWA":"JBI"}[brand]
    p = next((ROOT / "tests/fixtures/robodk").glob(f"{brand}_*/P05.{suffix}"))
    opts = {}
    if brand=="KUKA":
        opts["dat_text"] = p.with_suffix(".dat").read_text("utf8")
    if brand=="YASKAWA":
        opts["source_v_unit"] = "mm/s"
    return p.read_text("utf8"), opts


def lines(d):
    return [i for i in d.instructions if i.operation.kind=="linear"]


@pytest.mark.parametrize("source",["FANUC","KUKA","YASKAWA"])
def test_source_order_and_missing_fields(cv,source):
    s, opts = sample(source)
    job = cv.registry.get(source).parser.parse(s,**opts)
    moves = [a for a in job.actions if isinstance(a,MoveAction)]
    assert [a.velocity for a in moves]==[None,None,100,250,500]
    d = cv.code_preview(s,source,"ABB",**opts)
    a,b,c = lines(d)
    assert [i.operation.source_line for i in (a,b,c)]==[m.source_line for m in moves[2:]]
    assert ",v100," in a.code and ",v500," in c.code
    assert "v_tcp=250 mm/s" in b.code and "v250" not in d.code.lower()
    for field in ("v_ori","v_leax","v_reax","待確認"):
        assert field in " ".join(b.missing)
    assert b.status=="待映射" and b.operation.source_text==s.splitlines()[b.operation.source_line-1]


@pytest.mark.parametrize("source",["FANUC","KUKA","YASKAWA"])
@pytest.mark.parametrize("value",[FIELDS,[250,30,200,15],DECL])
def test_explicit(cv,source,value):
    text,opts=sample(source)
    d=cv.code_preview(text,source,"ABB",abb_speeddata={250:value},**opts)
    a,b,c=lines(d)
    assert ",v100," in a.code and ",v500," in c.code
    assert ",[250,30,200,15]," in b.code and b.status=="待映射"
    assert "TODO_ABB_SPEEDDATA" not in d.report()
    assert not any(m.field=="ABB_SPEEDDATA" for m in d.missing)
    assert ("transferSpeed" if value==DECL else "明示") in d.report()
    assert "v_tcp=250 mm/s" in lines(cv.code_preview(text,source,"ABB",**opts))[1].code


@pytest.mark.parametrize("value",[
    [250], [250,30,200], [250,30,200,15,0], dict(v_tcp=250), dict(FIELDS, extra=1),
    [251,30,200,15], [250,-1,200,15], [250,30,float("inf"),15], [250,30,200,float("nan")],
    [250,True,200,15], [250,"30",200,15], None, "v250", "VAR speeddata x := [250,30,200,15];",
    DECL+" Stop;", DECL.replace("250","249"), DECL.replace("30","-1"),
])
def test_invalid_record_keeps_tcp_only(cv,value):
    s,_=sample("FANUC")
    d=cv.code_preview(s,"FANUC","ABB",abb_speeddata={250:value})
    b=lines(d)[1]
    assert "v_tcp=250 mm/s" in b.code and "TODO_ABB_SPEEDDATA" in d.report()
    assert "無效" in d.report() and "Stop;" not in d.code and "v250" not in d.code.lower()


def test_core_preview_and_source_unchanged(cv):
    text,_=sample("FANUC")
    for mapping,expected in [(None,"v_tcp=250 mm/s"),({250:DECL},"[250,30,200,15]")]:
        r=cv.convert(text,"FANUC","ABB",abb_speeddata=mapping)
        assert not r.success and r.is_preview and expected in r.target_script
        assert any(x.source_line==36 and expected in x.target_text and x.status=="warning" for x in r.records)
        assert r.source_script==text and r.ir_program.source_brand=="FANUC"


def test_joint_percent_is_not_tcp(cv):
    d=cv.code_preview("J P[1] 50% FINE","FANUC","ABB",abb_speeddata={50:[50,30,200,15]})
    assert ",<速度>," in d.code and "[50," not in d.code and ",v50," not in d.code


def test_unknown_v_never_mapped(cv):
    s,_=sample("YASKAWA")
    d=cv.code_preview(s,"YASKAWA","ABB",abb_speeddata={250:DECL})
    assert all(",<速度>," in i.code for i in lines(d)) and "速度單位待確認" in d.report()


def test_explicit_precedence_and_decimal(cv):
    s="L P[1] 100.00mm/sec FINE\nL P[2] 12.5mm/sec FINE"
    d=cv.code_preview(s,"FANUC","ABB",abb_speeddata={100:[100,20,0,0],12.5:[12.5,3.75,100,1]})
    assert ",[100,20,0,0]," in lines(d)[0].code and ",[12.5,3.75,100,1]," in lines(d)[1].code
    assert ",v100," in lines(cv.code_preview(s,"FANUC","ABB"))[0].code


@pytest.mark.parametrize("speed",["0","-1"])
def test_invalid_tcp(cv,speed):
    d=cv.code_preview(f"L P[1] {speed}mm/sec FINE","FANUC","ABB")
    assert "無效" in d.report() and ",<速度>," in d.code


def test_invalid_override_does_not_silently_revert(cv):
    d=cv.code_preview("L P[1] 100mm/sec FINE","FANUC","ABB",abb_speeddata={100:[100,30]})
    assert "v_tcp=100 mm/s" in d.code and ",v100," not in d.code and "無效" in d.report()


def test_rw6_fixed_presets():
    from core.abb_speeddata import linear_speed
    presets=(5,10,20,30,40,50,60,80,100,150,200,300,400,500,600,800,
             1000,1500,2000,2500,3000,4000,5000,6000,7000)
    for speed in presets:
        assert linear_speed(speed).operand==f"v{speed}"
    for speed in (1,25,250,750,900,8000):
        assert linear_speed(speed).issue


def test_speeddata_is_abb_target_only(cv):
    s,_=sample("FANUC")
    for t in ("KUKA","YASKAWA","FANUC"):
        assert cv.code_preview(s,"FANUC",t,abb_speeddata={250:DECL})==cv.code_preview(s,"FANUC",t)


def test_json_keys_and_ambiguous_mapping(cv):
    text,_ = sample("FANUC")
    d=cv.code_preview(text,"FANUC","ABB",abb_speeddata={"250":FIELDS})
    assert ",[250,30,200,15]," in lines(d)[1].code
    conflict={250:FIELDS,"250.00":[250,60,200,15]}
    d=cv.code_preview(text,"FANUC","ABB",abb_speeddata=conflict)
    assert "無效" in d.report() and "v_tcp=250 mm/s" in lines(d)[1].code
    assert ",v100," in lines(d)[0].code and ",v500," in lines(d)[2].code
