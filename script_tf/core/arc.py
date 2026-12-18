"""Validation shared by the four offline circular source readers."""
import math

from core.ir import ArcAction, TeachingType
from core.termination import describe


def validate_arc(arc: ArcAction):
    """Only compare source Cartesian translations in one confirmed representation."""
    prefix = f"{arc.source_context.brand} line {arc.source_line}: 圓弧"
    if arc.velocity is not None and (not math.isfinite(arc.velocity) or arc.velocity <= 0):
        raise ValueError(prefix + "速度無效")
    points = (arc.start_point, arc.via_point, arc.target)
    xyz = []
    for i, point in enumerate(points):
        if i == 0 and point.teaching_type == TeachingType.AXIS and point.joint:
            continue
        pose = point.cartesian
        if point.teaching_type != TeachingType.POSE or not pose:
            raise ValueError(prefix + "缺少點位或點型不符")
        xyz.append((pose.x, pose.y, pose.z))
    if not all(math.isfinite(x) for p in xyz for x in p) or len(set(xyz)) != len(xyz):
        raise ValueError(prefix + "座標無效或點位重合")
    if len(xyz)==2:
        arc.geometry = "起點為關節值，缺少正運動學與工具標定，無法驗證三點共線"
        return arc
    a,b,c = xyz
    u,v = [[x-y for x,y in zip(p,a)] for p in (b,c)]
    cross = [u[i]*v[j]-u[j]*v[i] for i,j in ((1,2),(2,0),(0,1))]
    norm = math.hypot(*cross)
    if not math.isfinite(norm) or norm <= 1e-10 * math.hypot(*u)*math.hypot(*v):
        raise ValueError(prefix + "三點共線或數值退化")
    arc.geometry = "來源 XYZ 三點不共線，未驗證實際軌跡"
    return arc


def arc_note(a):
    ctx = a.source_context
    speed = (f"{a.velocity:g} mm/s" if a.velocity is not None else
             "來源 V 速度單位待確認" if ctx.brand=="YASKAWA" else "來源速度待確認")
    roles = "、".join(f"{label} {p.name} ({kind} L{line})"
                     for label,p,kind,line in zip(("起點","經過點","終點"),
                         (a.start_point,a.via_point,a.target),a.point_types,a.point_lines))
    extra = ""
    if ctx.brand=="KUKA":
        extra = "輔助點 ABC 僅保存原文，不作姿態約束；$VEL.CP 為來源設定，BAS 後生效值待核；"
    elif ctx.brand=="YASKAWA":
        extra = f"三筆 MOVC 同組，第一點與前一定位是否重合待確認；RCONF {ctx.configuration}；"
    if a.termination:
        extra += describe(a) + "；"
    return (f"圓弧 {'/'.join('L'+str(n) for n in a.source_lines)}；{roles}；{a.geometry}；{extra}"
            f"來源速度 L{a.speed_line or '?'} {ctx.speed_text}（{speed}），逼近 {ctx.blend or '未指定'}；"
            f"來源工具 {ctx.tool}、座標系 {ctx.frame}；目標點位、姿態、工具、座標系、速度及逼近映射待確認")
