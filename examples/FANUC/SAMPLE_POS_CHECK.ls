/PROG SAMPLE_POS_CHECK
/ATTR
OWNER       = MNEDITOR;
COMMENT     = "Cartesian and Joint POS Example";
PROG_SIZE   = 412;
CREATE      = DATE 26-01-01  TIME 08:00:00;
MODIFIED    = DATE 26-01-01  TIME 08:00:00;
FILE_NAME   = ;
VERSION     = 0;
LINE_COUNT  = 4;
MEMORY_SIZE = 740;
PROTECT     = READ_WRITE;
TCD:  STACK_SIZE    = 0,
      TASK_PRIORITY = 50,
      TIME_SLICE    = 0,
      BUSY_LAMP_OFF = 0,
      ABORT_REQUEST = 0,
      PAUSE_REQUEST = 0;
DEFAULT_GROUP = 1,*,*,*,*;
CONTROL_CODE  = 00000000 00000000;
/MN
   1:  UTOOL_NUM=1 ;
   2:  UFRAME_NUM=0 ;
   3:J P[1] 50% FINE    ;
   4:J P[2] 50% CNT30   ;
/POS
P[1]{
   GP1:
	UF : 0, UT : 1,
	J1=     0.000 deg,	J2=   -15.500 deg,	J3=    25.000 deg,
	J4=     0.000 deg,	J5=   -70.500 deg,	J6=     0.000 deg
};
P[2]{
   GP1:
	UF : 0, UT : 1,	CONFIG : 'N U T, 0, 0, 0',
	X =   550.000  mm,	Y =  -120.000  mm,	Z =   300.000  mm,
	W =  -180.000 deg,	P =     0.000 deg,	R =    45.000 deg
};
/END
