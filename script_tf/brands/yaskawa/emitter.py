import datetime as dt
from decimal import Decimal
import re

from core.emitter_base import BrandEmitter
from core.ir import CommentAction, WaitTimeAction


class YaskawaEmitter(BrandEmitter):
    """Generate an RB1 INFORM job for the supported non-motion subset."""

    def emit(self, program):
        name = re.sub(r"[^A-Z0-9_-]", "_", program.name.upper())[:32].strip("_-")
        name = name or "MAIN"
        lines = [
            "/JOB", f"//NAME {name}", "//POS", "///NPOS 0,0,0,0,0,0",
            "//INST", f"///DATE {dt.datetime.now():%Y/%m/%d %H:%M}",
            "///ATTR SC,RW", "///FRAME BASE", "///GROUP1 RB1", "NOP",
        ]
        for action in program.actions:
            line = action.source_line
            if isinstance(action, WaitTimeAction):
                ms = Decimal(str(action.duration))
                if not ms.is_finite() or ms < 0:
                    raise ValueError(f"L{line} invalid YASKAWA TIMER duration")
                lines.append(f"TIMER T={format(ms / 1000, 'f')}")
            elif isinstance(action, CommentAction):
                comment = action.text
                if any(not 32 <= ord(c) <= 126 for c in comment):
                    raise ValueError(f"L{line} YASKAWA comment must be printable ASCII")
                lines.append("'" + comment)
            else:
                raise ValueError(
                    f"L{line} YASKAWA output does not support {type(action).__name__}; "
                    "motion requires mapped target teaching points and motion parameters"
                )
        return "\r\n".join([*lines, "END", ""])
