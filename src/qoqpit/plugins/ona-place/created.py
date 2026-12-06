"""Keep the environment IDs accepted by Ona for each verified account."""

import json
import logging
import re
from hashlib import sha256
from uuid import UUID

from pydantic import JsonValue, TypeAdapter

from qoqpit.plugin_api import LifecycleError, PluginStore

REGISTRY = "created-machines.json"
IDS: TypeAdapter[list[str]] = TypeAdapter(list[str])
type Account = tuple[str, str, str]
log = logging.getLogger("qoqpit.ona_place")


def account_key(account: Account) -> str:
    return sha256(json.dumps(account, separators=(",", ":")).encode()).hexdigest()


def read_ids(entry: JsonValue) -> set[str]:
    ids = IDS.validate_python(entry, strict=True)
    if any(str(UUID(id)) != id for id in ids):
        raise ValueError("a kept Ona environment ID is invalid")
    return set(ids)


async def created_for(store: PluginStore, account: Account) -> set[str]:
    known = await store.read(REGISTRY, copy=True)
    return read_ids(known.get(account_key(account), []))


async def remember_created(store: PluginStore, account: Account, id: str) -> None:
    known = await store.read(REGISTRY, copy=True)
    key = account_key(account)
    ids = read_ids(known.get(key, []))
    if id not in ids:
        entries: list[JsonValue] = []
        entries.extend(sorted(ids | {id}))
        known[key] = entries
        await store.write(REGISTRY, known, copy=True)


async def keep_created(store: PluginStore, account: Account, id: str) -> None:
    try:
        await remember_created(store, account, id)
    except (OSError, ValueError, TypeError):
        log.warning("Ona created %s, but Qoqpit could not keep its creation record", id)


async def has_proof(store: PluginStore, account: Account, id: str) -> bool:
    try:
        return id in await created_for(store, account)
    except (OSError, ValueError, TypeError):
        return False


def accepted_id(output: str, pattern: str) -> str:
    ids: set[str] = set(
        re.findall(rf"(?i)(?:environment(?:[_ ]?id)?[\s:=\"']+|/details/)({pattern})\b", output)
    )
    ids.update(re.findall(rf"(?im)^\s*({pattern})\s*$", output))
    if len(ids) != 1:
        raise LifecycleError(
            "Ona did not return one environment ID. Check the Ona inventory before retrying.",
            cliExitStatus=0,
        )
    return ids.pop().lower()
