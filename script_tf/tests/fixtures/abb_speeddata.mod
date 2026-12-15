MODULE SpeedSample
    CONST robtarget pTest := [[450,-100,300],[0,1,0,0],[0,0,0,0],[9E9,9E9,9E9,9E9,9E9,9E9]];
    CONST speeddata sTravel := [500,30,200,15];
    PROC main()
        MoveL pTest,sTravel,fine,tool0;
    ENDPROC
ENDMODULE
