"""Use Gradio's Code frontend without its whitespace-stripping postprocess."""
import gradio as gr


class VerbatimCode(gr.Code):
    is_template = True

    def postprocess(self, value: str | None) -> str | None:
        return value
