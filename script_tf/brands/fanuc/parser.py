"""Retain native FANUC motion and signal context without target assumptions."""
from pathlib import Path
import re
import yaml

from core.parser_base import GenericParser as _GenericBase
from core.ir import (CommentAction, MoveAction, SetIOAction, WaitIOAction, SetToolAction,
                     SetBaseAction, SourceMotionContext, UnsupportedOffsetAction)
from core.fanuc_source import source_rows


class FANUCParser(_GenericBase):
    def __init__(self):
        super().__init__(yaml.safe_load(Path(__file__).with_name('definition.yaml').read_text(encoding='utf-8')))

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
            if isinstance(action, SetToolAction):
                tool = str(action.tool_id)
            elif isinstance(action, SetBaseAction):
                frame = str(action.base_id)
            elif isinstance(action, MoveAction):
                speed = re.search(r'\S+(?:mm/sec|%)', action.source_text)
                blend = re.search(r'\b(?:FINE|CNT\d+)\b', action.source_text)
                action.source_context = SourceMotionContext(
                    brand='FANUC', coordinate_system=frame, frame=frame, tool=tool,
                    representation='P reference; /POS unresolved', configuration='unresolved', group='unspecified',
                    speed_text=speed[0] if speed else 'unspecified', blend=blend[0] if blend else None,
                )
            elif isinstance(action, (SetIOAction, WaitIOAction)):
                action.source_signal = f'{"DO" if isinstance(action, SetIOAction) else "DI"}[{action.port}]'
        return program
