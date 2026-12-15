/PROG  NEW_PROGRAM
/ATTR
OWNER		= MNEDITOR;
COMMENT		= "";
PROG_SIZE	= 163;
CREATE		= DATE 25-09-11  TIME 23:06:10;
MODIFIED	= DATE 25-09-11  TIME 23:06:10;
FILE_NAME	= ;
VERSION		= 0;
LINE_COUNT	= 3;
MEMORY_SIZE	= 407;
PROTECT		= READ_WRITE;
STORAGE		= SHADOW;
TCD:  STACK_SIZE	= 0,
      TASK_PRIORITY	= 50,
      TIME_SLICE	= 0,
      BUSY_LAMP_OFF	= 0,
      ABORT_REQUEST	= 0,
      PAUSE_REQUEST	= 0;
DEFAULT_GROUP	= 1,*,*,*,*;
CONTROL_CODE	= 00000000 00000000;
LOCAL_REGISTERS	= 0,0,0;
/APPL

AUTO_SINGULARITY_HEADER;
  ENABLE_SINGULARITY_AVOIDANCE   : TRUE;
/MN
   1:  ! 設定工具與座標系 ;
   2:  UTOOL_NUM=1 ;
   3:  UFRAME_NUM=0 ;
   4:  WAIT 1(sec) ;
   5:  ! 移動到安全位置 ;
   6:  J P[1] 50% FINE ;
   7:  ! 接近取料點 ;
   8:  L P[2] 500mm/sec CNT50 ;
   9:  L P[3] 200mm/sec FINE ;
  10:  ! 夾取工件 ;
  11:  DO[1]=ON ;
  12:  WAIT 0.5(sec) ;
  13:  ! 確認夾取 ;
  14:  WAIT DI[1]=ON ;
  15:  ! 抬起 ;
  16:  L P[4] 300mm/sec FINE ;
  17:  ! 移動到放料位置 ;
  18:  J P[5] 80% CNT30 ;
  19:  L P[6] 200mm/sec FINE ;
  20:  ! 放開工件 ;
  21:  DO[1]=OFF ;
  22:  WAIT 0.3(sec) ;
  23:  ! 退回安全位置 ;
  24:  L P[7] 500mm/sec CNT50 ;
  25:  J P[1] 50% FINE ;
/POS
P[1]{
   GP1:
	UF : 0, UT : 1,
	J1=0.000 deg, J2=-15.500 deg, J3=25.000 deg,
  J4=0.000 deg, J5=-70.500 deg, J6=0.000 deg
};
P[2]{
   GP1:
	UF : 0, UT : 1,
	CONFIG : 'N U T, 0, 0, 0',
  X =   550.000  mm,	Y =  -120.000  mm,	Z =   300.000  mm,
	W =  -180.000 deg,	P =     0.000 deg,	R =    45.000 deg
};
P[3]{
   GP1:
	UF : 0, UT : 1,
	CONFIG : 'N U T, 0, 0, 0',
	X =   550.000  mm,	Y =  -120.000  mm,	Z =   220.000  mm,
	W =  -180.000 deg,	P =     0.000 deg,	R =    45.000 deg
};
P[4]{
   GP1:
	UF : 0, UT : 1,
	CONFIG : 'N U T, 0, 0, 0',
	X =   550.000  mm,	Y =  -120.000  mm,	Z =   320.000  mm,
	W =  -180.000 deg,	P =     0.000 deg,	R =    45.000 deg
};
P[5]{
   GP1:
	UF : 0, UT : 1,
	CONFIG : 'N U T, 0, 0, 0',
	X =   450.000  mm,	Y =   180.000  mm,	Z =   320.000  mm,
	W =  -180.000 deg,	P =     0.000 deg,	R =   -45.000 deg
};
P[6]{
   GP1:
	UF : 0, UT : 1,
	CONFIG : 'N U T, 0, 0, 0',
  X =   450.000  mm,	Y =   180.000  mm,	Z =   220.000  mm,
	W =  -180.000 deg,	P =     0.000 deg,	R =   -45.000 deg
};
P[7]{
   GP1:
	UF : 0, UT : 1,
	CONFIG : 'N U T, 0, 0, 0',
	X =   450.000  mm,	Y =   180.000  mm,	Z =   350.000  mm,
	W =  -180.000 deg,	P =     0.000 deg,	R =   -45.000 deg
};
/END
