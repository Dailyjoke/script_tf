"""P08 source facts are not commissioned target data."""
from pathlib import Path
from itertools import permutations
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.converter import Converter
from core.registry import BrandRegistry

EXT = dict(FANUC="LS", ABB="mod", KUKA="src", YASKAWA="JBI")


@pytest.fixture(scope="module")
def cv():
    reg = BrandRegistry()
    reg.load_all()
    return Converter(reg)


def sample(brand, variant=""):
    if brand == "YASKAWA":
        variant = {"TOOL":"TOO","FRAME":"FRA"}.get(variant,variant)
    name = "P08" + ("_"+variant if variant else "")
    p = next((ROOT / "tests/fixtures/robodk").glob(f"{brand}_*/{name}.{EXT[brand]}"))
    return (p.read_text("cp932" if variant=="2CA" else "utf8"),
            dict(dat_text=p.with_suffix(".dat").read_text("utf8")) if brand=="KUKA" else {})


def parse(cv, brand, variant=""):
    s, opts = sample(brand,variant)
    return cv.registry.get(brand).parser.parse(s,**opts)


def events(job, kind):
    return [e for e in job.frame_events if e.kind==kind]


def test_selection_only_is_not_a_target_slot(cv):
    r = cv.convert("UTOOL_NUM=2\nUFRAME_NUM=3","FANUC","KUKA")
    assert "$TOOL=TOOL_DATA[2]" not in r.target_script
    assert "$BASE=BASE_DATA[3]" not in r.target_script
    assert r.is_preview and not r.success and "待映射" in r.report()


def test_kuka_no_slot_copy(cv):
    s="$TOOL=TOOL_DATA[3]\n$BASE=BASE_DATA[2]"
    r=cv.convert(s,"KUKA","FANUC")
    assert "UTOOL_NUM=3" not in r.target_script and "UFRAME_NUM=2" not in r.target_script
    assert r.is_preview and not r.success and "待映射" in r.report()


@pytest.mark.parametrize("variant,tool,frame", [("","1","9"),("TOOL","2","9"),("FRAME","1","2")])
def test_fanuc(cv,variant,tool,frame):
    job=parse(cv,"FANUC",variant)
    assert [e.name for e in events(job,"select")]==["UFRAME_NUM","UTOOL_NUM"]
    assert [(e.tool,e.frame) for e in events(job,"motion")]==[(tool,frame)]*2
    pts=events(job,"point")
    assert [(e.tool,e.frame) for e in pts]==[(tool,frame)]*2
    assert pts[-1].poses[0].representation=="XYZWPR"
    assert pts[-1].poses[0].values[0]==698.140
    writes=events(job,"write")
    assert [(e.line,e.frame) for e in writes]==([] if variant=="FRAME" else [(31,"9")])
    assert all("!" not in e.raw for e in writes)


def test_fanuc_conflict(cv):
    s,_=sample("FANUC","TOOL")
    d=cv.code_preview(s.replace("UF : 9, UT : 2","UF : 4, UT : 3"),"FANUC","KUKA")
    assert "UF/UT 不一致" in d.report() and "L40" in d.report() and "L35" in d.report()


@pytest.mark.parametrize("variant,z,x",[("",0,0),("TOOL",200,0),("FRAME",0,50)])
def test_abb(cv,variant,z,x):
    job=parse(cv,"ABB",variant)
    t,w=events(job,"definition")
    assert (t.line,w.line)==(12,15)
    assert t.poses[0].values==(0,0,z,1,0,0,0)
    assert w.poses[0].values==(x,0,0,1,0,0,0)
    assert w.poses[1].basis=="uframe" and w.attributes["ufprog"] is True
    assert t.poses[0].units==("mm",)*3+("1",)*4
    assert [(m.tool,m.frame) for m in events(job,"motion")]==[(t.name,w.name)]*2
    assert events(job,"point")[-1].poses[0].values[:3]==(1040.160,660.738,725.129)


def test_bad_quaternion(cv):
    text,_=sample("ABB","TOOL")
    bad=text.replace("[1.00000000,","[0.00000000,",1)
    job=cv.registry.get("ABB").parser.parse(bad)
    assert any(e.line==12 and not e.poses for e in events(job,"unknown"))
    assert "四元數" in cv.code_preview(bad,"ABB","FANUC").report()


@pytest.mark.parametrize("variant,tool,base,z,x",[("","1","1",0,0),("TOOL","2","1",200,0),("FRAME","1","2",0,50)])
def test_kuka(cv,variant,tool,base,z,x):
    job=parse(cv,"KUKA",variant)
    b,t=events(job,"assign")
    assert (b.name,b.poses[0].basis,b.poses[0].values[0])==("$BASE","WORLD",x)
    assert (t.name,t.poses[0].basis,t.poses[0].values[2])==("$TOOL","FLANGE",z)
    assert not events(job,"write")
    assert [(m.tool,m.frame,m.attributes["fdat_line"]) for m in events(job,"motion")]==[(tool,base,9),(tool,base,12)]
    assert [e.line for e in events(job,"bas")][-2:]==[54,62]
    assert all("生效" in m.diagnostic for m in events(job,"motion"))


@pytest.mark.parametrize("variant,tool,x",[("","1",778.327),("TOOL","2",778.327),("FRAME","1",828.327)])
def test_gp12(cv,variant,tool,x):
    job=parse(cv,"YASKAWA",variant)
    p,q=events(job,"point")
    assert p.poses[0].units==("pulse",)*6 and p.poses[0].basis is None
    assert p.tool==q.tool==tool and q.frame is None
    assert q.poses[0].basis=="BASE" and q.poses[0].values[0]==x
    assert not events(job,"write")


@pytest.mark.parametrize("variant,slot", [("CAR","1"),("2CA","9")])
def test_gp12_comparison(cv,variant,slot):
    from core.frames import compare_base
    ref=parse(cv,"YASKAWA","ORG")
    other=parse(cv,"YASKAWA",variant)
    assert compare_base(ref,ref)[0].distance_mm==0
    assert compare_base(ref,parse(cv,"YASKAWA"))[0].distance_mm is None
    first,mid=compare_base(ref,other)
    assert first.distance_mm==pytest.approx(1188,abs=0.001) and first.tool==slot
    assert mid.distance_mm==0
    assert [(e.line,e.tool) for e in events(other,"write")]==([(42,"9")] if variant=="2CA" else [])
    s,_=sample("YASKAWA",variant)
    assert "1188" not in cv.code_preview(s,"YASKAWA","ABB").report()
    d=cv.code_preview(s,"YASKAWA","ABB",reference_program=ref)
    assert "1188" in d.report() and "不可採用" in d.report() and "1188" in d.code


@pytest.mark.parametrize("s,t",list(permutations(EXT,2)))
@pytest.mark.parametrize("v",["","TOOL","FRAME"])
def test_draft(cv,s,t,v):
    src,opts=sample(s,v)
    d=cv.code_preview(src,s,t,**opts)
    group=[i for i in d.instructions if i.operation.kind in ("joint","linear")]
    assert [i.operation.kind for i in group]==["joint","linear"]
    assert all(i.status=="待映射" for i in group)
    assert "TODO_TOOL_FRAME" in d.report()
    assert not re.search(r"(?im)^\s*(?:\$TOOL|\$BASE|TOOL_DATA|BASE_DATA|UFRAME|UTOOL|SETTOOL|PERS (?:tool|wobj)data)",d.code)
    if s=="YASKAWA":
        assert "不重複" in d.report()
    if s=="KUKA":
        assert "BAS" in d.report() and "生效" in d.report()


def test_dynamic_selection_displaces_static_number(cv):
    s="UTOOL_NUM=1\nUTOOL_NUM=R[1]\nL P[1] 100mm/sec FINE"
    job=cv.registry.get("FANUC").parser.parse(s)
    assert events(job,"unknown")[0].line==2
    assert events(job,"motion")[0].tool is None
    assert "動態選號未知" in cv.code_preview(s,"FANUC","KUKA").report()


def test_selection_data_write_and_unknown_are_distinct(cv):
    s="$TOOL = TOOL_DATA[3]\nBASE_DATA[7]={X 50,Y 0,Z 0,A 0,B 0,C 0}\n$BASE=external"
    job=cv.registry.get("KUKA").parser.parse(s)
    assert [(e.kind,e.tool,e.frame) for e in job.frame_events]==[
        ("select","3",None),("write",None,"7"),("unknown",None,None)]
    assert not events(job,"unknown")[0].poses


def test_selection_only_has_reviewable_draft(cv):
    for t in ("ABB","KUKA","YASKAWA"):
        d=cv.code_preview("UTOOL_NUM=2\nUFRAME_NUM=3","FANUC",t)
        assert "UTOOL_NUM=2" in d.code and "UFRAME_NUM=3" in d.code
        assert "待映射" in d.report()


def test_pr_draft_is_not_selection_only(cv):
    src=(ROOT.parent/"examples/FANUC/SAMPLE_PR_V11.ls").read_text("utf8")
    d=cv.code_preview(src,"FANUC","ABB")
    assert any(i.operation.kind=="linear" for i in d.instructions)
    assert "僅為來源選號" not in d.report() and "TODO_CALIBRATION_DATA" in d.report()
