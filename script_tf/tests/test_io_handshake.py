"""Offline, deliberately unrelated test addresses. No production wiring."""
import sys
import json
from pathlib import Path
from itertools import permutations
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.converter import Converter
from core.registry import BrandRegistry
from core.ir import (IODirection, SetIOAction, WaitIOAction, SetNamedDigitalOutputAction,
                     WaitNamedDigitalInputAction, MoveAction)

WIRING = json.loads((ROOT/"tests/fixtures/io_handshake.json").read_text("utf8"))
SIGNALS = {s:data["source"] for s,data in WIRING.items()}
ADDR = {s:data["target"] for s,data in WIRING.items()}
PAIRS = list(permutations(SIGNALS, 2))
DIR = [IODirection.OUTPUT, IODirection.INPUT]
TABLE = {(s, direction, SIGNALS[s][i], t): (direction, ADDR[t][i])
         for s,t in PAIRS for i,direction in enumerate(DIR)}
IO = (SetIOAction, WaitIOAction, SetNamedDigitalOutputAction, WaitNamedDigitalInputAction)


@pytest.fixture(scope="module")
def cv():
    registry = BrandRegistry()
    registry.load_all()
    return Converter(registry)


def fixture(s, name):
    p = next((ROOT / "tests/fixtures/robodk").glob(s+"_*"+"/"+name+{"FANUC":".LS","KUKA":".src","ABB":".mod","YASKAWA":".JBI"}[s]))
    return p.read_text("utf8"), (dict(dat_text=p.with_suffix(".dat").read_text("utf8")) if s=="KUKA" else {})


@pytest.mark.parametrize("s,t",PAIRS)
@pytest.mark.parametrize("name",["P07","P10"])
def test_sequence(cv,s,t,name):
    text,opts=fixture(s,name)
    program=cv.registry.get(s).parser.parse(text,**opts)
    actions=[a for a in program.actions if isinstance(a,IO)]
    assert [a.direction for a in actions]==[DIR[0],DIR[1],DIR[0]]
    assert [a.value for a in actions]==[True,True,False]
    assert [getattr(a,"signal",None) or a.source_signal for a in actions]==[*SIGNALS[s],SIGNALS[s][0]]
    assert all(text.splitlines()[a.source_line-1]==a.source_text for a in actions)
    sequence=[a.source_line for a in program.actions if isinstance(a,(*IO,MoveAction))]
    assert [sequence.index(a.source_line) for a in actions]==([0,1,2] if name=="P07" else [4,5,9])
    assert len(sequence)==(3 if name=="P07" else 12)
    with pytest.raises(ValueError,match="I/O"):
        cv.convert(text,s,t,**opts)
    for mode in ("none","full","missing","conflict"):
        table=TABLE.copy()
        key=(s,DIR[1],SIGNALS[s][1],t)
        if mode=="missing":
            del table[key]
        if mode=="conflict":
            table[key]=(DIR[0],ADDR[t][0])
        draft=cv.code_preview(text,s,t,**opts,io_map=None if mode=="none" else table)
        relevant=[i for i in draft.instructions if i.operation.source_line in sequence]
        assert [i.operation.source_line for i in relevant]==sequence
        trio=[i for i in relevant if i.operation.source_line in {a.source_line for a in actions}]
        assert [i.operation.value for i in trio]==[True,True,False]
        assert all(i.code and i.code in draft.code for i in trio)
        assert draft.missing
        assert all(i.status=="待映射" for i in trio)
        if mode=="full":
            assert all(str(ADDR[t][j]) in i.code for i,j in zip(trio,[0,1,0]))
            assert "TODO_IO_MAPPING" not in draft.report()
        elif mode=="conflict":
            assert "方向衝突" in draft.report() and str(ADDR[t][0]) not in trio[1].code
        else:
            assert str(ADDR[t][1]) not in trio[1].code and trio[1].missing


@pytest.mark.parametrize("s,t",PAIRS)
def test_timeout(cv,s,t):
    text,opts=fixture(s,"P07_TMO")
    line={"FANUC":35,"KUKA":51,"ABB":24,"YASKAWA":19}[s]
    with pytest.raises(ValueError) as exc:
        cv.convert(text,s,t,**opts)
    assert "逾時" in str(exc.value) and text.splitlines()[line-1].strip() in str(exc.value)
    try:
        draft=cv.code_preview(text,s,t,io_map=TABLE,**opts)
    except ValueError as err:
        assert "逾時" in str(err) and text.splitlines()[line-1].strip() in str(err)
    else:
        assert "逾時" in draft.report() and text.splitlines()[line-1].strip().strip("; ") in draft.report()
        assert not any(i.operation.kind=="wait_input" for i in draft.instructions)


@pytest.mark.parametrize("s,old,new",[
    ("ABB","D_IN_1, 1","D_IN_1, 0"), ("FANUC","DI[1]=ON","DI[1]=OFF"),
    ("KUKA","$IN[1]==TRUE","$IN[1]==FALSE"), ("YASKAWA","IN#(1)=ON","IN#(1)=OFF")])
def test_wait_false(cv,s,old,new):
    text,opts=fixture(s,"P07")
    text=text.replace(old,new)
    actions=cv.registry.get(s).parser.parse(text,**opts).actions
    assert [a.value for a in actions if isinstance(a,IO)]==[True,False,False]
    for t in SIGNALS.keys()-{s}:
        draft=cv.code_preview(text,s,t,io_map=TABLE,**opts)
        wait=next(i for i in draft.instructions if i.operation.kind=="wait_input")
        assert {"FANUC":"OFF","KUKA":"FALSE","ABB":",0;","YASKAWA":"OFF"}[t] in wait.code


@pytest.mark.parametrize("s,text",[
    ("FANUC","WAIT DI[1]=ON AND DI[2]=OFF"),
    ("KUKA","WAIT FOR ($IN[1]==TRUE OR $IN[2]==TRUE)"),
    ("KUKA","$OUT[1]=TRUE OR $IN[2]"),
    ("FANUC","DO[1]=OFF IF DI[2]=ON"),
])
def test_no_prefix_match(cv,s,text):
    assert not any(isinstance(a,IO) for a in cv.registry.get(s).parser.parse(text).actions)


@pytest.mark.parametrize("bad",[True,0,-1,"1","1]=ON\nDO[2"])
def test_invalid_mapped_port(cv,bad):
    table=TABLE.copy()
    table["ABB",DIR[0],"D_OUT_1","FANUC"]=(DIR[0],bad)
    draft=cv.code_preview("SetDO D_OUT_1,1;","ABB","FANUC",io_map=table)
    assert "無效" in draft.report() and "DO[<輸出:D_OUT_1>]" in draft.code


def test_abb_incompatible_alias(cv):
    table=TABLE.copy()
    table["FANUC",DIR[1],"DI[1]","ABB"]=(DIR[1],"TESTGRIP")
    draft=cv.code_preview("DO[1]=ON\nWAIT DI[1]=ON","FANUC","ABB",io_map=table)
    assert "方向衝突" in draft.report()
    assert "testgrip" not in draft.code.lower()


@pytest.mark.parametrize("s,text",[
    ("KUKA","$OUT[1]=TRUE\nWAIT FOR ($IN[1]==TRUE)"),
    ("FANUC","DO[1]=ON\nWAIT DI[1]=ON"),
    ("ABB","SetDO 1,1;\nWaitDI 1,1;"),
    ("YASKAWA",fixture("YASKAWA","P07")[0]),
])
def test_unmapped_alone_cannot_reach_emitter(cv,s,text):
    for t in SIGNALS.keys()-{s}:
        with pytest.raises(ValueError,match="I/O"):
            cv.convert(text,s,t)
