"""Retain native FANUC motion and signal context without target assumptions."""
from pathlib import Path
import re
import yaml

from core.parser_base import GenericParser as _GenericBase
from core.ir import (CommentAction, MoveAction, SetIOAction, WaitIOAction, SetToolAction,
                     SetBaseAction, SourceMotionContext, UnsupportedOffsetAction)
from core.fanuc_source import source_rows, classify_instruction
from core.ir import RawAction
from core.wait_timeout import fanuc_wait
from core.termination import annotate
from brands.fanuc.frames import collect as collect_frames
from brands.fanuc.arc import join_circular


class FANUCParser(_GenericBase):
    def __init__(self):
        super().__init__(yaml.safe_load(Path(__file__).with_name('definition.yaml').read_text(encoding='utf-8')))

    def _try_match(self, stripped, line_num, raw_line):
        code = re.sub(r"^\d+\s*:\s*", "", stripped).split("!")[0].strip().rstrip(";").strip()
        match = re.fullmatch(r"(UTOOL_NUM|UFRAME_NUM)\s*=\s*(.*)",code,re.I)
        if match:
            source = dict(source_line=line_num, source_text=raw_line)
            if not re.fullmatch(r"\d+",match[2]):
                return RawAction(raw_text=code,warning="動態選號未知",**source)
            if match[1].upper()=="UTOOL_NUM":
                return SetToolAction(tool_id=int(match[2]),**source)
            return SetBaseAction(base_id=int(match[2]),**source)
        return super()._try_match(stripped.split("!")[0],line_num,raw_line)

    def parse(self, script, program_name=''):
        # Inspect complete /MN rows before the generic prefix parser can lose
        # a motion modifier. Metadata and source comments are not instructions.
        native_actions = {}
        rows, _ = source_rows(script)
        for line, raw, text in rows:
            if text.startswith('!'):
                native_actions[line] = CommentAction(source_line=line, source_text=raw, text=text[1:].strip())
                continue
            instruction = text.split('!', 1)[0]
            if re.match(r'^(?:WAIT\s+DI|DO)\s*\[', instruction, re.I):
                if re.search(r'\bTIMEOUT\b', instruction, re.I):
                    native_actions[line] = fanuc_wait(rows, line, raw, instruction.strip())
                    continue
                kind, args = classify_instruction(instruction.strip())
                if kind != 'io':
                    native_actions[line] = RawAction(source_line=line, source_text=raw, raw_text=text,
                                                     warning="不支援複合 I/O 條件")
                else:
                    cls = SetIOAction if args[0] == 'DO' else WaitIOAction
                    native_actions[line] = cls(source_line=line, source_text=raw, port=int(args[1]),
                                               value=args[2] == 'ON')
                continue
            if not re.match(r'^[JL]\s+(?:P|PR)\s*\[', instruction, re.I):
                continue
            offset = re.search(r'\b(Tool_Offset|Offset)\s*,\s*PR\s*\[', instruction, re.I)
            if offset:
                register = re.match(r'\s*(\d+)\s*\]', instruction[offset.end():])
                native_actions[line] = UnsupportedOffsetAction(
                    source_line=line, source_text=raw, raw_text=text,
                    modifier='Tool_Offset' if offset[1].lower() == 'tool_offset' else 'Offset',
                    offset_register=register[1] if register else None,
                    warning='來源偏移運動尚未轉換；不能以普通運動代替。')
        program = super().parse(script, program_name)
        program.actions = [native_actions.get(action.source_line, action) for action in program.actions]
        program.metadata['fanuc_source'] = script
        tool = frame = 'unspecified'
        for action in program.actions:
            if isinstance(action,RawAction) and re.match(r"^(UTOOL|UFRAME)_NUM\s*=",action.raw_text,re.I):
                if action.raw_text.upper().startswith("UTOOL_NUM"):
                    tool = 'unspecified'
                else:
                    frame = 'unspecified'
            elif isinstance(action, SetToolAction):
                tool = str(action.tool_id)
            elif isinstance(action, SetBaseAction):
                frame = str(action.base_id)
            elif isinstance(action, MoveAction):
                speed = re.search(r'\S+(?:mm/sec|%)', action.source_text)
                blend = re.search(r'\b(?:FINE|CNT\d+)\b', action.source_text.split('!')[0], re.I)
                action.source_context = SourceMotionContext(
                    brand='FANUC', coordinate_system=frame, frame=frame, tool=tool,
                    representation='P reference; /POS unresolved', configuration='unresolved', group='unspecified',
                    speed_text=speed[0] if speed else 'unspecified', blend=blend[0] if blend else None,
                )
            elif isinstance(action, (SetIOAction, WaitIOAction)):
                action.source_signal = f'{"DO" if isinstance(action, SetIOAction) else "DI"}[{action.port}]'
        join_circular(program, rows, script)
        annotate(program, script, "FANUC")
        collect_frames(program, script)
        return program
