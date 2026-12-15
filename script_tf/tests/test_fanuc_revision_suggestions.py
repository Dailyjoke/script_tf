from core.fanuc_source import revision_suggestions

BASE = """/PROG TEST
/ATTR
LINE_COUNT = 3;
/MN
 1: UTOOL_NUM=1 ;
 2: J P[1] 50% FINE ;
 3: L P[2] 200mm/sec FINE ;
 4: ! kept ;
/POS
P[1]{
 GP1:
 UF : 0, UT : 1,
 CONFIG : 'N U T, 0, 0, 0',
 J1=0 deg, J2=0 deg, J3=0 deg, J4=0 deg, J5=0 deg, J6=0 deg
};
P[2]{
 GP1:
 UF : 0, UT : 0,
 CONFIG : 'N U T, 0, 0, 0',
 X=1 mm, Y=2 mm, Z=3 mm, W=0 deg, P=0 deg, R=0 deg
};
/END
"""


def test_three_fanuc_suggestions_include_editor_lines():
    result = revision_suggestions(BASE.replace('\n', '\r\n'))
    assert len(result) == 3
    assert 'L3' in result[0] and '4 筆編號行' in result[0]
    assert 'L13' in result[1] and 'P[1]' in result[1]
    assert 'L18' in result[2] and 'UTOOL_NUM=1（L5）' in result[2]


def test_clean_or_unknown_tool_does_not_invent_mismatch():
    clean = BASE.replace('LINE_COUNT = 3', 'LINE_COUNT = 4')
    clean = clean.replace(" CONFIG : 'N U T, 0, 0, 0',\n", '', 1)
    assert revision_suggestions(clean.replace('UT : 0', 'UT : 1')) == []
    assert revision_suggestions(clean.replace('UTOOL_NUM=1', 'UTOOL_NUM=R[1]')) == []
