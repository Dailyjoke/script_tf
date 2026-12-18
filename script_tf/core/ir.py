"""
中間表示層 (Intermediate Representation)

所有品牌的劇本都會先轉換為這個統一格式，
再從 IR 生成目標品牌的劇本。類似編譯器的 IR 概念。

座標單位統一：
  - 線性: mm
  - 角度: deg
  - 線性速度: mm/s
  - 角速度: deg/s
  - 加速度: mm/s²
  - 時間: ms
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class MotionType(Enum):
    """運動類型"""
    JOINT = "joint"          # 關節運動 (PTP)
    LINEAR = "linear"        # 直線運動 (LIN)
    CIRCULAR = "circular"    # 圓弧運動 (CIRC)


class TeachingType(Enum):
    UNKNOWN = "unknown"
    POSE = "pose"
    AXIS = "axis"


class BlendMode(Enum):
    """過渡模式"""
    FINE = "fine"            # 精確定位（到點停止）
    CONTINUOUS = "continuous" # 指定逼近意圖，實際是否連續仍取決於控制器和前後動作
    UNKNOWN = "unknown"      # 來源未宣告，不可套用目標預設值


class IOType(Enum):
    """I/O 類型"""
    DIGITAL = "digital"
    ANALOG = "analog"


class IODirection(Enum):
    INPUT = "input"
    OUTPUT = "output"


class SignalEdge(Enum):
    """信號邊緣"""
    HIGH = True
    LOW = False


# ──────────────────────────────────────────────
# 座標與位置
# ──────────────────────────────────────────────

@dataclass
class CartesianPose:
    """笛卡爾座標位置"""
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    rx: float = 0.0   # 繞 X 軸旋轉 (deg)
    ry: float = 0.0   # 繞 Y 軸旋轉 (deg)
    rz: float = 0.0   # 繞 Z 軸旋轉 (deg)


@dataclass
class JointPose:
    """關節角度位置"""
    joints: list[float] = field(default_factory=list)  # 各軸角度 (deg)


@dataclass(frozen=True)
class QuaternionPose:
    """Native RAPID translation and quaternion, without Euler conversion."""
    x: float
    y: float
    z: float
    quaternion: tuple[float, float, float, float]
    robconf: tuple[int, ...]
    extax: tuple[float, ...]


@dataclass
class Position:
    """通用位置：可以是笛卡爾或關節座標，或具名點位"""
    cartesian: Optional[CartesianPose | QuaternionPose] = None
    joint: Optional[JointPose] = None
    name: Optional[str] = None  # 具名點位 (如 P[1], p1 等)
    teaching_type: TeachingType = TeachingType.UNKNOWN


# ──────────────────────────────────────────────
# IR 動作節點
# ──────────────────────────────────────────────

@dataclass
class IRAction:
    """所有 IR 動作的基底類別"""
    source_line: Optional[int] = None     # 原始劇本行號（用於報告）
    source_text: Optional[str] = None     # 原始劇本文字
    comment: Optional[str] = None         # 註解


@dataclass(frozen=True)
class BlendParameter:
    name: str
    value: str
    unit: str
    line: int | None
    origin: str = "source"


@dataclass(frozen=True)
class PathTermination:
    raw: Optional[str]
    line: int
    motion: str
    parameters: tuple[BlendParameter, ...] = ()


@dataclass(frozen=True)
class SourceMotionContext:
    """Native source semantics, not target motion parameters or mappings."""
    brand: str
    coordinate_system: str
    representation: str
    tool: str
    configuration: str
    group: str
    frame: str
    speed_text: str
    blend: Optional[str] = None
    motion_data: Optional[str] = None
    apo_data: tuple[BlendParameter, ...] = ()


@dataclass
class MoveAction(IRAction):
    """移動動作"""
    motion_type: MotionType = MotionType.LINEAR
    target: Position = field(default_factory=Position)
    velocity: Optional[float] = None         # mm/s 或 deg/s
    velocity_percent: Optional[float] = None # 百分比速度 (0-100)
    acceleration: Optional[float] = None     # mm/s²
    blend_mode: BlendMode = BlendMode.FINE
    blend_radius: Optional[float] = None     # mm (連續過渡時的圓角半徑)
    # 圓弧運動的中間點
    via_point: Optional[Position] = None
    source_motion_params: dict[str, str] = field(default_factory=dict)
    source_context: Optional[SourceMotionContext] = None
    termination: Optional[PathTermination] = None


@dataclass
class ArcAction(MoveAction):
    """A single native arc. The inherited target is the end point."""
    motion_type: MotionType = field(default=MotionType.CIRCULAR, init=False)
    blend_mode: BlendMode = BlendMode.UNKNOWN
    start_point: Position = field(default_factory=Position)
    source_lines: tuple[int, ...] = ()
    point_lines: tuple[int, ...] = ()
    point_types: tuple[str, ...] = ()
    point_sources: tuple[str, ...] = ()
    speed_line: Optional[int] = None
    geometry: str = ""


@dataclass
class SetIOAction(IRAction):
    """設定 I/O 輸出"""
    direction: IODirection = field(default=IODirection.OUTPUT, init=False)
    io_type: IOType = IOType.DIGITAL
    port: int = 0
    value: bool | float = False  # digital: bool, analog: float
    source_signal: Optional[str] = None



@dataclass
class SetLogicalOutputAction(IRAction):
    signal: str = ""
    value: bool = False


@dataclass
class SetNamedDigitalOutputAction(IRAction):
    """A controller signal name requiring explicit target I/O mapping."""
    signal: str = ""
    value: bool = False
    direction: IODirection = field(default=IODirection.OUTPUT, init=False)


@dataclass
class WaitNamedDigitalInputAction(IRAction):
    """Wait for a named input; never coerce its name into a numeric port."""
    signal: str = ""
    value: bool = True
    direction: IODirection = field(default=IODirection.INPUT, init=False)


@dataclass
class WaitIOAction(IRAction):
    """等待 I/O 輸入"""
    direction: IODirection = field(default=IODirection.INPUT, init=False)
    io_type: IOType = IOType.DIGITAL
    port: int = 0
    value: bool | float = True
    timeout: Optional[float] = None  # ms, None = 無限等待
    source_signal: Optional[str] = None


@dataclass
class TimedWaitAction(IRAction):
    """Source-only bounded wait. Never dispatch as a plain digital wait."""
    source_signal: str = ""
    direction: IODirection = field(default=IODirection.INPUT, init=False)
    value: bool = True
    raw_time: Optional[str] = None
    unit: Optional[str] = None
    timeout_ms: Optional[float] = None
    timer_line: Optional[int] = None
    behavior: str = "unresolved"
    flag: Optional[str] = None
    branch_target: Optional[str] = None
    jumps: dict[int, str] = field(default_factory=dict)
    jump_lines: dict[int, int] = field(default_factory=dict)
    normal_line: Optional[int] = None
    timeout_line: Optional[int] = None
    evidence: dict[int, str] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)


@dataclass
class WaitTimeAction(IRAction):
    """等待指定時間"""
    duration: float = 0.0  # ms


@dataclass
class SetToolAction(IRAction):
    """設定工具座標"""
    tool_id: int = 0
    name: Optional[str] = None


@dataclass
class SetBaseAction(IRAction):
    """設定基座標"""
    base_id: int = 0
    name: Optional[str] = None


@dataclass
class SetSpeedAction(IRAction):
    """設定全域速度覆寫"""
    velocity: Optional[float] = None         # mm/s
    velocity_percent: Optional[float] = None # %


@dataclass
class CommentAction(IRAction):
    """純註解行"""
    text: str = ""


@dataclass
class CallAction(IRAction):
    """呼叫子程式 / 巨集"""
    program_name: str = ""
    arguments: list[str] = field(default_factory=list)


@dataclass
class RawAction(IRAction):
    """無法解析的原始指令（保留原文，標記警告）"""
    raw_text: str = ""
    warning: str = "此指令無法自動轉換，需人工確認"


@dataclass
class UnsupportedOffsetAction(RawAction):
    """A complete native offset motion, never a nominal MoveAction."""
    modifier: str = ""
    offset_register: Optional[str] = None


# ──────────────────────────────────────────────
# IR 劇本（完整的動作序列）
# ──────────────────────────────────────────────

@dataclass
class FramePose:
    basis: str | None
    representation: str
    values: tuple[float, ...]
    units: tuple[str, ...]


@dataclass
class FrameEvent:
    """Source evidence only. A reference is not an effective transform."""
    kind: str
    line: int
    raw: str
    name: str
    tool: str | None = None
    frame: str | None = None
    poses: tuple[FramePose, ...] = ()
    attributes: dict = field(default_factory=dict)
    diagnostic: str = ""
    origin: str = "source"


@dataclass
class IRProgram:
    """完整的 IR 劇本"""
    name: str = ""
    source_brand: str = ""
    actions: list[IRAction] = field(default_factory=list)
    # 點位表：具名點位的實際座標
    positions: dict[str, Position] = field(default_factory=dict)
    # 元資料
    metadata: dict[str, str] = field(default_factory=dict)
    frame_events: list[FrameEvent] = field(default_factory=list)

    def add(self, action: IRAction) -> None:
        self.actions.append(action)

    @property
    def warnings(self) -> list[RawAction]:
        """取得所有無法轉換的動作"""
        return [a for a in self.actions if isinstance(a, RawAction)]

    @property
    def action_count(self) -> int:
        return len(self.actions)
