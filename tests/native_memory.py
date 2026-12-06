"""Write a fixture marker only to a stand-in's native history."""

import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

REMEMBER = "Keep a private marker in this conversation."
RECALL = "What private marker did you keep in this conversation?"
KEPT = "Private marker kept."
FIELD = "qoqpit_fixture_native_marker"


def remembered(path: Path) -> str:
    for line in path.read_bytes().splitlines():
        value = json.loads(line).get(FIELD)
        if isinstance(value, str):
            return value
    raise ValueError("the stand-in has no marker in its native history")


def answer(path: Path, prompt: str) -> str | None:
    if address := os.environ.get("QOQPIT_TEST_ADDRESS"):
        _use_model_key(address)
    if prompt == REMEMBER:
        with path.open("a", encoding="utf-8") as file:
            print(json.dumps({FIELD: uuid4().hex}), file=file)
        return KEPT
    if prompt == RECALL:
        return remembered(path)
    return None


def _use_model_key(address: str) -> None:
    parsed = urlsplit(address)
    assert parsed.scheme == "http"
    assert parsed.hostname == "127.0.0.1"
    key = os.environ["QOQPIT_TEST_KEY"]
    request = Request(address, data=b"{}", headers={"Authorization": f"Bearer {key}"})
    with urlopen(request, timeout=3) as reply:
        assert reply.status == 204
