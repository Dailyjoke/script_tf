import pytest
from ui import app

@pytest.mark.parametrize("seconds,expected", [
    ("0.5","0.50"), ("0.01","0.01"), ("655.35","655.35"),
    ("0.501",None), ("0.50000000000000000000000000001",None),
    ("0",None), ("655.36",None)])
def test_wait_exact(seconds,expected):
    raw=f"  1: WAIT {seconds}(sec) ; ! clamp"
    code,report,_=app.do_convert('/MN\n'+raw+'\n/END','FANUC','YASKAWA')
    assert app._preview_active
    if expected:
        assert "' TIMER T="+expected in code
    else:
        assert "TIMER T=" not in code and 'TODO_UNSUPPORTED_SYNTAX' in code
    assert 'L2' in code and raw.strip() in code
