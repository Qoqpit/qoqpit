"""Read and replace collections of records without throwing away unreadable entries."""

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.data import KeptFiles, keep_unreadable, read_json, stored_fields

log = logging.getLogger(__name__)
IDENTIFIER = re.compile(r"[A-Za-z0-9-]{1,100}")


class Record(ApiModel):
    id: str


@dataclass
class Remainder:
    fields: dict[str, Any] = field(default_factory=dict)
    entries: list[Any] = field(default_factory=list)
    ids: set[str] = field(default_factory=set)


def load_records[T: Record](
    path: Path,
    collection: str,
    model: type[T],
) -> tuple[dict[str, T], Remainder]:
    fields = read_json(path)
    entries = fields.pop(collection, [])
    if not isinstance(entries, list):
        keep_unreadable(path)
        return {}, Remainder()

    records: dict[str, T] = {}
    remaining = Remainder(fields)
    for position, entry in enumerate(entries):
        try:
            record = model.model_validate(entry, extra="allow")
        except ValidationError as error:
            _unreadable(path, position, entry, error.error_count(), remaining)
            continue
        records[record.id] = record
    return records, remaining


def _unreadable(path: Path, position: int, entry: Any, problems: int, remaining: Remainder) -> None:
    remaining.entries.append(entry)
    id = entry.get("id") if isinstance(entry, dict) else None
    if isinstance(id, str):
        remaining.ids.add(id)
    label = id if isinstance(id, str) and IDENTIFIER.fullmatch(id) else f"number {position}"
    log.warning("record %s in %s is unreadable: %d problems", label, path.name, problems)


def save_records[T: Record](
    path: Path, collection: str, records: dict[str, T], remaining: Remainder, files: KeptFiles
) -> None:
    entries = [stored_fields(record) for record in records.values()]
    files.json(path, {**remaining.fields, collection: [*remaining.entries, *entries]})
