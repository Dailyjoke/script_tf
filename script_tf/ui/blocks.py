"""App-scoped download headers; keep Gradio file/auth/path checks intact."""
import gradio as gr
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware


class DownloadHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        if (request.method in {'GET', 'HEAD'} and '/gradio_api/file=' in request.url.path
                and response.status_code in {200, 206}):
            disposition = response.headers.get('content-disposition', 'attachment')
            response.headers['content-disposition'] = (
                'attachment' + disposition[len('inline'):] if disposition.startswith('inline') else disposition
            )
        return response


class ScriptTFBlocks(gr.Blocks):
    is_template = True

    def launch(self, *args, **kwargs):
        app_kwargs = dict(kwargs.pop('app_kwargs', None) or {})
        middleware = list(app_kwargs.get('middleware', []))
        middleware.append(Middleware(DownloadHeadersMiddleware))
        app_kwargs['middleware'] = middleware
        return super().launch(*args, app_kwargs=app_kwargs, **kwargs)
