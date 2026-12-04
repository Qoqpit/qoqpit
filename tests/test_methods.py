"""Methods are tested in-process through `Kernel.call`, with no HTTP or WebSocket."""

from importlib.metadata import version

import pytest

from qoqpit.kernel.api.table import INVALID_PARAMS, METHOD_NOT_FOUND, ApiModel, RpcError
from qoqpit.kernel.core import Kernel

pytestmark = pytest.mark.anyio


async def test_kernel_info() -> None:
    assert await Kernel().call("kernel.info") == {
        "name": "qoqpit",
        "version": version("qoqpit"),
        "apiVersion": "v1",
    }


async def test_an_unknown_method_is_method_not_found() -> None:
    with pytest.raises(RpcError) as error:
        await Kernel().call("kernel.nothing")
    assert error.value.code == METHOD_NOT_FOUND


async def test_wrong_params_are_invalid_params() -> None:
    with pytest.raises(RpcError) as error:
        await Kernel().call("kernel.ping", {"message": 7})
    assert error.value.code == INVALID_PARAMS
    with pytest.raises(RpcError) as error:
        await Kernel().call("kernel.info", {"unexpected": True})
    assert error.value.code == INVALID_PARAMS


class Greeting(ApiModel):
    name: str


class Greeted(ApiModel):
    text: str


async def test_a_method_is_one_typed_declaration() -> None:
    kernel = Kernel()

    @kernel.table.namespace("example").method("greet")
    async def greet(params: Greeting) -> Greeted:
        """Greet someone."""
        return Greeted(text=f"Hello, {params.name}")

    assert await kernel.call("example.greet", {"name": "Ada"}) == {"text": "Hello, Ada"}
    discovered = await kernel.call("rpc.discover")
    assert {"name": "example.greet", "summary": "Greet someone."}.items() <= next(
        method for method in discovered["methods"] if method["name"] == "example.greet"
    ).items()


def test_a_method_without_types_is_refused() -> None:
    kernel = Kernel()
    namespace = kernel.table.namespace("example")

    async def untyped(params):  # type: ignore[no-untyped-def]  # the declaration under test
        return params

    with pytest.raises(TypeError):
        namespace.method("untyped")(untyped)


async def test_a_name_is_declared_once_and_well_formed() -> None:
    kernel = Kernel()

    async def greet(params: Greeting) -> Greeted:
        return Greeted(text=params.name)

    with pytest.raises(ValueError, match="declared twice"):
        kernel.table.namespace("kernel").method("info")(greet)
    with pytest.raises(ValueError, match="not a method or topic name"):
        kernel.table.namespace("example").method("Greet me")(greet)
    with pytest.raises(ValueError, match="not a namespace"):
        kernel.table.namespace("Example")
