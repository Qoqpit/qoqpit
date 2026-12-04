"""The kernel's HTTP application."""

from importlib.metadata import version

from pydantic import BaseModel
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

NAME = "qoqpit"


class KernelVersion(BaseModel):
    name: str
    version: str


def kernel_version() -> KernelVersion:
    return KernelVersion(name=NAME, version=version(NAME))


def create_app() -> Starlette:
    answer = kernel_version().model_dump()

    async def version_endpoint(request: Request) -> JSONResponse:
        return JSONResponse(answer)

    return Starlette(routes=[Route("/version", version_endpoint, methods=["GET"])])
