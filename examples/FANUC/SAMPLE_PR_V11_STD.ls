/PROG SAMPLE_PR_V11_STD
/ATTR
OWNER       = MNEDITOR;
COMMENT     = "v1.1 PR Def-Use with Explicit mm and deg Units";
/MN
   1:  UTOOL_NUM=1 ;
   2:  UFRAME_NUM=0 ;
   3:  ! 情境 A: Cartesian 整筆賦值 -> 修改第 3 分量 (Z) -> LIN 運動 ;
   4:  PR[1]=P[1] ;
   5:  PR[1,3]=PR[1,3]+50 ;
   6:L PR[1] 200mm/sec FINE ;
   7:  ! 情境 B: Joint 整筆賦值 -> 修改第 3 分量 (A3) -> PTP 運動 ;
   8:  PR[2]=P[2] ;
   9:  PR[2,3]=PR[2,3]-10 ;
  10:J PR[2] 50% FINE ;
  11:  ! 情境 C (反例): 未初始化整筆點位即寫入第 3 分量並執行 LIN ;
  12:  PR[3,3]=100 ;
  13:L PR[3] 300mm/sec FINE ;
/POS
P[1]{
   GP1:
	UF : 0, UT : 1,	CONFIG : 'N U T, 0, 0, 0',
	X =   550.000  mm,	Y =  -120.000  mm,	Z =   300.000  mm,
	W =  -180.000 deg,	P =     0.000 deg,	R =    45.000 deg
};
P[2]{
   GP1:
	UF : 0, UT : 1,
	J1=     0.000 deg,	J2=   -15.500 deg,	J3=    25.000 deg,
	J4=     0.000 deg,	J5=   -70.500 deg,	J6=     0.000 deg
};
/END
