MODULE MAIN
  PROC main()
! [WARNING] /PROG PICK_PLACE -- 此指令無法自動轉換，需人工確認
! [WARNING] /ATTR -- 此指令無法自動轉換，需人工確認
! [WARNING] /MN -- 此指令無法自動轉換，需人工確認
! 設定工具與座標系
    ! Set tool: tool1
! [NO TEMPLATE] set_base
! 移動到安全位置
    MoveAbsJ 1,,fine,;
! 接近取料點
    MoveL 2,500,z,;
    MoveL 3,200,fine,;
! 夾取工件
    SetDO do_1,1;
    WaitTime 0.5;
! 確認夾取
    WaitDI di_1,ON;
! 抬起
    MoveL 4,300,fine,;
! 移動到放料位置
    MoveAbsJ 5,,z,;
    MoveL 6,200,fine,;
! 放開工件
    SetDO do_1,0;
    WaitTime 0.3;
! 退回安全位置
    MoveL 7,500,z,;
    MoveAbsJ 1,,fine,;
! [WARNING] /END -- 此指令無法自動轉換，需人工確認
  ENDPROC
ENDMODULE