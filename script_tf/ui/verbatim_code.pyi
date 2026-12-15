"""Use Gradio's Code frontend without its whitespace-stripping postprocess."""
import gradio as gr

from gradio.events import Dependency

class VerbatimCode(gr.Code):
    is_template = True

    def postprocess(self, value: str | None) -> str | None:
        return value
    from typing import Callable, Literal, Sequence, Any, TYPE_CHECKING
    from gradio.blocks import Block
    if TYPE_CHECKING:
        from gradio.components import Timer
        from gradio.components.base import Component