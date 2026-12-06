"""JSON-RPC 2.0: one request, or a batch, in; responses out."""

import json
import logging
from typing import Any

from pydantic import ValidationError

from qoqpit.kernel.api.table import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    ApiModel,
    Caller,
    Method,
    MethodTable,
    RpcError,
)

log = logging.getLogger(__name__)

Response = dict[str, Any]


def _arguments(table: MethodTable, method: Method, params: dict[str, Any]) -> ApiModel:
    try:
        return method.params.model_validate(params)
    except ValidationError as invalid:
        unknown = [
            item["loc"]
            for item in invalid.errors(include_input=False)
            if item["type"] == "extra_forbidden"
        ]
        if not unknown:
            raise
        if method.name not in table.reported_unknown_params:
            table.reported_unknown_params.add(method.name)
            log.warning("%s ignored unknown parameters %r", method.name, unknown)
    return method.params.model_validate(params, extra="ignore")


def error_response(id: Any, error: RpcError) -> Response:
    body: dict[str, Any] = {"code": error.code, "message": error.message}
    if error.data is not None:
        body["data"] = error.data
    return {"jsonrpc": "2.0", "id": id, "error": body}


def _valid_id(id: Any) -> bool:
    return id is None or (isinstance(id, int | float | str) and not isinstance(id, bool))


async def _run(table: MethodTable, name: str, params: Any, caller: Caller) -> Any:
    method = table.methods.get(name)
    if method is None:
        raise RpcError(METHOD_NOT_FOUND, "Method not found", {"method": name})
    if not isinstance(params, dict):
        raise RpcError(INVALID_PARAMS, "Invalid params: pass them by name")
    try:
        arguments = _arguments(table, method, params)
    except ValidationError as invalid:
        raise RpcError(
            INVALID_PARAMS,
            "Invalid params",
            json.loads(invalid.json(include_url=False, include_input=False)),
        ) from None
    return method.result.dump_python(await method.run(arguments, caller), mode="json")


async def answer_request(table: MethodTable, request: Any, caller: Caller) -> Response | None:
    if not isinstance(request, dict) or not _valid_id(request.get("id")):
        return error_response(None, RpcError(INVALID_REQUEST, "Invalid Request"))
    is_notification = "id" not in request
    id = request.get("id")
    name, params = request.get("method"), request.get("params", {})
    if request.get("jsonrpc") != "2.0" or not isinstance(name, str):
        return error_response(id, RpcError(INVALID_REQUEST, "Invalid Request"))
    try:
        result = await _run(table, name, params, caller)
    except RpcError as error:
        return None if is_notification else error_response(id, error)
    except Exception:
        log.exception("%s failed", name)
        failure = RpcError(INTERNAL_ERROR, "Internal error")
        return None if is_notification else error_response(id, failure)
    return None if is_notification else {"jsonrpc": "2.0", "id": id, "result": result}


async def answer(table: MethodTable, message: Any, caller: Caller) -> Any:
    """The response to a parsed message, or None when nothing is to be sent back."""
    if not isinstance(message, list):
        return await answer_request(table, message, caller)
    if not message:
        return error_response(None, RpcError(INVALID_REQUEST, "Invalid Request"))
    responses = [await answer_request(table, request, caller) for request in message]
    return [response for response in responses if response is not None] or None


def parse_text(text: str | bytes) -> Any:
    try:
        message = json.loads(text)
    except ValueError:
        raise RpcError(PARSE_ERROR, "Parse error") from None
    if isinstance(message, list) and not message:
        raise RpcError(INVALID_REQUEST, "Invalid Request")
    return message


async def answer_text(table: MethodTable, text: str | bytes, caller: Caller) -> Any:
    try:
        message = parse_text(text)
    except RpcError as error:
        return error_response(None, error)
    return await answer(table, message, caller)
