MODULE ABB_SAMPLE
    ! PREVIEW ONLY - synthetic pick/place teaching example; not deployable.
    ! Based on fanuc_sample.ls, ruby_sample.script and kuka_sample.src.
    ! All poses/configurations are invented, not converted or taught.
    ! tool0/wobj0 are demonstration frames, not the source Tool[1]/Base[0].
    ! doGripper/diGripped require reviewed EIO configuration; no physical mapping.
    ! Joint speeds below are independent examples, not converted percentages.
    ! fine deliberately stops at each point; CNT/CONT/C_DIS are not mapped.
    CONST robtarget pHome := [[400,0,400],[0,1,0,0],[0,0,0,0],[9E9,9E9,9E9,9E9,9E9,9E9]];
    CONST robtarget pApproach := [[450,-100,300],[0,1,0,0],[0,0,0,0],[9E9,9E9,9E9,9E9,9E9,9E9]];
    CONST robtarget pPick := [[450,-100,250],[0,1,0,0],[0,0,0,0],[9E9,9E9,9E9,9E9,9E9,9E9]];
    CONST robtarget pLift := [[450,-100,350],[0,1,0,0],[0,0,0,0],[9E9,9E9,9E9,9E9,9E9,9E9]];
    CONST robtarget pAbovePlace := [[450,100,350],[0,1,0,0],[0,0,0,0],[9E9,9E9,9E9,9E9,9E9,9E9]];
    CONST robtarget pPlace := [[450,100,250],[0,1,0,0],[0,0,0,0],[9E9,9E9,9E9,9E9,9E9,9E9]];
    CONST robtarget pRetreat := [[450,100,350],[0,1,0,0],[0,0,0,0],[9E9,9E9,9E9,9E9,9E9,9E9]];

    PROC main()
        ! Establish synthetic home, approach and pick.
        MoveJ pHome,v100,fine,tool0\WObj:=wobj0;
        MoveL pApproach,v500,fine,tool0\WObj:=wobj0;
        MoveL pPick,v200,fine,tool0\WObj:=wobj0;
        ! Logical gripper signals only; EIO names must be configured separately.
        SetDO doGripper,1;
        WaitTime 0.5;
        WaitDI diGripped,1;
        ! Lift, transfer and place.
        MoveL pLift,v300,fine,tool0\WObj:=wobj0;
        MoveJ pAbovePlace,v200,fine,tool0\WObj:=wobj0;
        MoveL pPlace,v200,fine,tool0\WObj:=wobj0;
        SetDO doGripper,0;
        WaitTime 0.3;
        ! Retreat and return home.
        MoveL pRetreat,v500,fine,tool0\WObj:=wobj0;
        MoveJ pHome,v100,fine,tool0\WObj:=wobj0;
    ENDPROC
ENDMODULE
