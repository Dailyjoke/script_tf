"""Native source frame evidence. Never apply a transform to a source point."""
from dataclasses import dataclass
from math import dist

from core.ir import FrameEvent, MoveAction

XYZ_ANGLES = ("mm",)*3 + ("deg",)*3


def motion_events(program):
    for a in program.actions:
        if isinstance(a, MoveAction) and a.source_context:
            c = a.source_context
            def known(value):
                return None if value in (None, "unspecified", "未指定") else value
            yield FrameEvent("motion", a.source_line, a.source_text, a.target.name,
                             known(c.tool), known(c.frame))


@dataclass(frozen=True)
class BaseComparison:
    name: str
    line: int
    original_line: int | None
    tool: str | None
    original_tool: str | None
    distance_mm: float | None
    delta_mm: tuple[float, ...] | None


def compare_base(original, candidate):
    """Explicit reference only. Match identifiers, never program names or order."""
    def points(job):
        if job.source_brand != "YASKAWA":
            raise ValueError("只能比對同一機構、同一基準的 Yaskawa 來源")
        return {e.name:e for e in job.frame_events if e.kind=="point"}

    reference = points(original)
    result = []
    for name, current in points(candidate).items():
        old = reference.get(name)
        delta = distance = None
        if (old and old.poses and current.poses and old.frame == current.frame
                and original.metadata.get("yaskawa.group1")==candidate.metadata.get("yaskawa.group1")
                and all(e.poses[0].basis=="BASE" and e.poses[0].representation=="RECTAN"
                        for e in (old,current))):
            a, b = old.poses[0].values[:3], current.poses[0].values[:3]
            delta = tuple(y-x for x,y in zip(a,b))
            distance = dist(a,b)
        result.append(BaseComparison(name, current.line, old.line if old else None,
                                     current.tool, old.tool if old else None, distance, delta))
    return result


def frame_notes(program, *, standalone):
    """Report native data separately from the target code and source comments."""
    for e in program.frame_events:
        if standalone and e.kind=="select" and program.source_brand=="FANUC":
            yield e.line, f"TODO_TOOL_FRAME L{e.line} {e.raw.strip()} 僅為來源選號，目標槽位待映射"
        if e.diagnostic:
            prefix = "DAT " if e.origin=="DAT" else ""
            yield e.line, f"TODO_TOOL_FRAME {prefix}L{e.line} {e.name} {e.diagnostic}；目標工具／工作座標待映射"


def comparison_notes(program, reference):
    for p in compare_base(reference, program):
        distance = p.distance_mm
        status = ("基準不足或非同基準直角點，無法比較" if distance is None else
                  f"XYZ 差 {distance:.3f} mm，偏差點不可採用" if distance else
                  "XYZ 相同，姿態與工具仍待核")
        yield p.line, (f"TODO_TOOL_FRAME {p.name} L{p.line} 與指定原始基準 L{p.original_line or '?'} "
                       f"TOOL {p.original_tool} → {p.tool}，{status}")
