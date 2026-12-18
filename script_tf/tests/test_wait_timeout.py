"""Static path checks, not robot execution."""
from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.converter import Converter
from core.registry import BrandRegistry
from core.ir import IODirection, WaitIOAction, WaitNamedDigitalInputAction


@pytest.fixture(scope="module")
def cv():
    reg = BrandRegistry()
    reg.load_all()
    return Converter(reg)


def timed(cv, brand, text, **opts):
    actions = cv.registry.get(brand).parser.parse(text, **opts).actions
    assert not any(isinstance(a, (WaitIOAction, WaitNamedDigitalInputAction)) for a in actions)
    wait, = [a for a in actions if type(a).__name__ == "TimedWaitAction"]
    assert wait.source_text == text.splitlines()[wait.source_line - 1]
    return wait


F = "$WAITTMOUT=5000\nWAIT DI[2]=OFF TIMEOUT, LBL[7]\nJMP LBL[8]\nLBL[7]\nPAUSE\nLBL[8]"
A = r"WaitDI ready,0\MaxTime:=2.5;"
K = """$TIMER_STOP[3]=TRUE
$TIMER[3]=-5000
$TIMER_STOP[3]=FALSE
WAIT FOR ($IN[4]==FALSE OR $TIMER_FLAG[3])
$TIMER_STOP[3]=TRUE
IF $TIMER_FLAG[3] THEN
HALT
ENDIF
$OUT[1]=FALSE"""
Y = """/JOB
//NAME TEST
//POS
///NPOS 0,0,0,0,0,0
//INST
///ATTR SC,RW,RJ
///GROUP1 RB1
NOP
WAIT IN#(2)=OFF T=5.00
END"""


def test_fanuc_paths(cv):
    w = timed(cv, "FANUC", F)
    assert (w.source_signal,w.value,w.timeout_ms,w.raw_time,w.unit)==("DI[2]",False,5000,"5000","ms")
    assert (w.timer_line,w.normal_line,w.timeout_line,w.branch_target)==(1,3,4,"LBL[7]")
    assert w.behavior=="jump" and not w.issues
    assert w.jump_lines=={3:6}


@pytest.mark.parametrize("text,issue",[(F.replace("LBL[7]\nPAUSE","LBL[6]\nPAUSE"),"標籤"),
    (F+"\nLBL[7]","標籤"),(F.split("\n",1)[1],"WAITTMOUT"),(F.replace("5000","-1"),"計時")])
def test_fanuc_missing(cv,text,issue):
    assert issue in str(timed(cv,"FANUC",text).issues)


@pytest.mark.parametrize("text,mode,line",[(A,"stop",None),
    (A+"\nSetDO done,1;\nERROR\nRAISE;\nENDPROC","error_handler",3),
    (A.replace(";",r"\TimeFlag:=expired;")+"\nIF expired THEN\nStop;\nENDIF","time_flag",2)])
def test_abb_paths(cv,text,mode,line):
    w=timed(cv,"ABB",text)
    assert (w.source_signal,w.value,w.timeout_ms,w.unit)==("ready",False,2500,"s")
    assert (w.behavior,w.timeout_line)==(mode,line)
    if mode=="time_flag":
        assert w.flag=="expired" and w.normal_line==2
    if mode=="stop":
        assert w.timeout_line is None and w.branch_target is None


def test_abb_scope(cv):
    w=timed(cv,"ABB",A+"\nENDPROC\nPROC other()\nERROR\nRAISE;\nENDPROC")
    assert w.behavior=="stop"


def test_abb_unchecked_flag(cv):
    w=timed(cv,"ABB",A.replace(";",r"\TimeFlag:=late;"))
    assert w.behavior=="time_flag" and w.flag=="late" and w.issues


def test_kuka_paths(cv):
    w=timed(cv,"KUKA",K)
    assert (w.source_signal,w.value,w.raw_time,w.timeout_ms,w.unit)==("$IN[4]",False,"-5000",5000,"ms")
    assert (w.timer_line,w.flag,w.branch_target,w.timeout_line,w.normal_line)==(2,"$TIMER_FLAG[3]","IF",7,9)
    assert not w.issues


@pytest.mark.parametrize("text",[K.replace("-5000","5.000"),K.replace("-5000","0"),
    K.replace("$TIMER[3]","$TIMER[4]"),K.replace("$TIMER_STOP[3]=FALSE",""),
    K.split("IF")[0],K.replace("ENDIF",""),K.replace("-5000","-5.5")])
def test_kuka_bad_timer_or_branch(cv,text):
    assert timed(cv,"KUKA",text).issues


def test_yaskawa_no_branch(cv):
    w=timed(cv,"YASKAWA",Y)
    assert (w.source_signal,w.value,w.raw_time,w.timeout_ms,w.unit)==("IN#(2)",False,"5.00",5000,"s")
    assert w.normal_line==w.timeout_line==10 and w.behavior=="continue" and not w.branch_target


def test_kuka_original_positive_value_and_retry(cv):
    path=next((ROOT / "tests/fixtures/robodk").glob("KUKA_*/P07_TMO.src"))
    w=timed(cv,"KUKA",path.read_text("utf8"),dat_text=path.with_suffix(".dat").read_text("utf8"))
    assert w.timeout_ms is None and w.raw_time=="5.000" and w.timer_line==49
    assert w.jumps=={55:"START_TIMER"} and w.jump_lines=={55:46}
    assert w.normal_line==57 and w.timeout_line==54 and w.issues


def test_fanuc_original_pause_is_not_timeout_action(cv):
    path=next((ROOT / "tests/fixtures/robodk").glob("FANUC_*/P07_TMO.LS"))
    w=timed(cv,"FANUC",path.read_text("utf8"))
    assert (w.normal_line,w.timeout_line)==(36,38)
    assert "PAUSE" in w.evidence[37] and "正常" in str(w.issues)


@pytest.mark.parametrize("value,expected",[("0.01",10),("655.35",655350)])
def test_inform_bounds(cv,value,expected):
    assert timed(cv,"YASKAWA",Y.replace("5.00",value)).timeout_ms==expected


@pytest.mark.parametrize("brand,text",[("ABB",A.replace("2.5","-1")),("ABB",A.replace("2.5","t")),
    ("YASKAWA",Y.replace("5.00","0")),("YASKAWA",Y.replace("5.00","655.36")),
    ("YASKAWA",Y.replace("5.00","0.001"))])
def test_invalid_duration(cv,brand,text):
    w=timed(cv,brand,text)
    assert w.timeout_ms is None and w.issues


@pytest.mark.parametrize("s,text,signal",[("FANUC",F,"DI[2]"),("ABB",A,"ready"),
                                           ("KUKA",K,"$IN[4]"),("YASKAWA",Y,"IN#(2)")])
def test_no_plain_wait_even_mapped(cv,s,text,signal):
    t="KUKA" if s!="KUKA" else "FANUC"
    direction=IODirection.INPUT
    for mapping in (None,{(s,direction,signal,t):(direction,12)}):
        with pytest.raises(ValueError) as e:
            cv.code_preview(text,s,t,io_map=mapping)
        assert "逾時" in str(e.value) and "等價" in str(e.value)
        assert ("缺少目標 I/O" in str(e.value)) == (mapping is None)
    with pytest.raises(ValueError,match="逾時"):
        cv.convert(text,s,t)
