"""P09 source semantics and non-deployable circular drafts."""
from itertools import permutations
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.converter import Converter
from core.registry import BrandRegistry
from core.ir import MotionType, MoveAction, TeachingType

SUFFIX = {"FANUC":"LS", "ABB":"mod", "KUKA":"src", "YASKAWA":"JBI"}
COMMAND = {"FANUC":"C ", "ABB":"MoveC ", "KUKA":"CIRC ", "YASKAWA":"MOVC "}


@pytest.fixture(scope="module")
def cv():
    r = BrandRegistry()
    r.load_all()
    return Converter(r)


def sample(s):
    p = next((ROOT / "tests/fixtures/robodk").glob(f"{s}_*/P09.{SUFFIX[s]}"))
    return p.read_text("utf8"), ({"dat_text":p.with_suffix(".dat").read_text("utf8")} if s=="KUKA" else {})


def moves(cv,s,unit=None):
    text, opts = sample(s)
    if s=="YASKAWA":
        opts["source_v_unit"]=unit
    program=cv.registry.get(s).parser.parse(text,**opts)
    return [a for a in program.actions if isinstance(a,MoveAction)]


@pytest.mark.parametrize("s,t",list(permutations(SUFFIX,2)))
def test_p09(cv,s,t):
    text,opts=sample(s)
    group=moves(cv,s,"mm/s")
    assert [m.motion_type for m in group]==[MotionType.JOINT,MotionType.JOINT,MotionType.CIRCULAR]
    arc=group[-1]
    assert arc.velocity==100
    assert arc.source_lines=={"FANUC":(37,38),"ABB":(28,),"KUKA":(65,),"YASKAWA":(35,36,37)}[s]
    assert arc.source_text=="\n".join(text.splitlines()[n-1] for n in arc.source_lines)
    assert len(arc.point_sources)==3
    assert arc.start_point.teaching_type==(TeachingType.POSE if s=="YASKAWA" else TeachingType.AXIS)
    assert arc.via_point.teaching_type==arc.target.teaching_type==TeachingType.POSE
    assert arc.source_context.blend=={"FANUC":"FINE","ABB":"z1","KUKA":"C_DIS","YASKAWA":None}[s]
    assert arc.via_point.cartesian.x==pytest.approx({"FANUC":903.541,"ABB":1238.28,"KUKA":1136.06,"YASKAWA":973.577}[s])
    assert arc.target.cartesian.y==pytest.approx({"FANUC":623.258,"ABB":660.738,"KUKA":572.692,"YASKAWA":622.091}[s])
    if s=="YASKAWA":
        opts["source_v_unit"]="mm/s"
    draft=cv.code_preview(text,s,t,**opts)
    circles=[i for i in draft.instructions if i.operation.kind=="circular"]
    assert len(circles)==1 and circles[0].status=="待映射"
    assert COMMAND[t] in circles[0].code
    assert all(row in draft.code for row in circles[0].code.splitlines())
    assert all(x in draft.report() for x in ["起點","經過點","終點","工具","姿態","逼近","100 mm/s"])
    assert [i.operation.kind for i in draft.instructions if i.operation.kind in ("joint","linear","circular")]==["joint","joint","circular"]
    with pytest.raises(ValueError,match="圓弧"):
        cv.convert(text,s,t,**opts)


def test_yaskawa_units(cv):
    text,_=sample("YASKAWA")
    assert moves(cv,"YASKAWA")[-1].velocity is None
    assert moves(cv,"YASKAWA","cm/min")[-1].velocity==pytest.approx(100/6)
    assert "速度單位待確認" in cv.code_preview(text,"YASKAWA","KUKA").report()
    assert "MOVC" in cv.preview(text,"YASKAWA","ABB").report()
    for s in ("FANUC","ABB","KUKA"):
        text,opts=sample(s)
        for unit,token in [(None,"<速度>"),("mm/s","100.0"),("cm/min","600")]:
            draft=cv.code_preview(text,s,"YASKAWA",target_v_unit=unit,**opts)
            arc=next(i for i in draft.instructions if i.operation.kind=="circular")
            assert arc.code.count("MOVC ")==3 and arc.code.count("V="+token)==3


@pytest.mark.parametrize("s,old,new",[
    ("FANUC","P[4] 100mm/sec FINE ;",""),
    ("FANUC","C P[3]","C P[1]"),
    ("FANUC","P[4]{","P[7]{"),
    ("FANUC","P[4] 100mm/sec FINE ;","P[4] 100mm/sec FINE Offset,PR[1] ;"),
    ("ABB","[[1238.280,368.834,767.989]","[[1238.280,368.834]"),
    ("ABB","PERS jointtarget APPROACH","PERS robtarget APPROACH"),
    ("ABB","[0.12155059,-0.00000000,0.99258524,0.00000000]","[0,0,0,0]"),
    ("KUKA","{X 1136.060","{A1 1136.060"),
    ("KUKA","Y 572.692,",""),
    ("YASKAWA","MOVC C00004 V=100.0",""),
    ("YASKAWA","MOVC C00003 V=100.0","MOVC C00003 V=100.0\nMOVC C00003 V=100.0"),
    ("YASKAWA","MOVC C00002","MOVC C00000"),
    ("YASKAWA","MOVC C00003","MOVC C00099"),
    ("YASKAWA","MOVC C00003","TIMER T=1.00\nMOVC C00003"),
    ("YASKAWA","MOVC C00003","CALL JOB:SUB\nMOVC C00003"),
    ("YASKAWA","MOVC C00003 V=100.0","MOVC C00003 V=300.0"),
    ("YASKAWA","973.577,253.350,317.789","778.327,253.350,309.991"),
    ("YASKAWA","MOVC C00003","MOVC C00002"),
])
def test_unproven_group(cv,s,old,new):
    text,opts=sample(s)
    assert old in text
    target="ABB" if s!="ABB" else "KUKA"
    with pytest.raises(ValueError,match="圓弧|共線"):
        cv.code_preview(text.replace(old,new,1),s,target,**opts)


def test_dat_start_and_velocity_evidence(cv):
    src,opts=sample("KUKA")
    arc=moves(cv,"KUKA")[-1]
    assert "DAT L11" in arc.point_sources[0] and arc.speed_line==57
    with pytest.raises(ValueError,match="DAT"):
        cv.code_preview(src,"KUKA","ABB")
    missing=src.replace("$VEL.CP = 0.10000","")
    assert "來源速度待確認" in cv.code_preview(missing,"KUKA","ABB",**opts).report()


def test_abb_orientation_is_not_euler(cv):
    arc=moves(cv,"ABB")[-1]
    assert arc.via_point.cartesian.quaternion==(0.12155059,0,0.99258524,0)
    assert arc.target.cartesian.robconf==(0,-1,0,0)
    assert arc.target.cartesian.extax==(9e9,)*6


def test_fanuc_explicit_cartesian_collinear(cv):
    text,_=sample("FANUC")
    records="\n".join(f"P[{i}]{{GP1: UF:9, UT:1, CONFIG:'N U T, 0,0,0', "
                      f"X={i} mm,Y=0 mm,Z=0 mm,W=0 deg,P=0 deg,R=0 deg}};" for i in range(1,5))
    with pytest.raises(ValueError,match="共線"):
        cv.code_preview(text.split("/POS")[0]+"/POS\n"+records+"\n/END","FANUC","ABB")
