"""A string setting that holds a JSON list, described so that a client edits it as rows of
fields instead of as text."""

from dataclasses import dataclass
from typing import Literal

from qoqpit.kernel.api.table import ApiModel

Shape = Literal["strings", "objects", "keyed"]
"""strings: a list of strings, each the value of the one field. objects: a list of objects
with the fields. keyed: an object whose keys are the first field and whose values are
objects with the other fields."""


@dataclass(frozen=True, kw_only=True)
class ItemField:
    """One field of an item of a listed setting."""

    name: str
    label: str
    number: bool = False
    """A number rather than a string."""
    optional: bool = False
    """Left out of the item when empty."""
    example: str = ""
    """What a value looks like, shown in the empty field."""


@dataclass(frozen=True, kw_only=True)
class SettingList:
    """How a string setting's JSON value is shown as rows: what one item is called, its
    fields, the shape of the JSON, and the id of the place an item gives, if any, with its
    fields named in braces, such as `ssh-{id}`."""

    item: str
    fields: tuple[ItemField, ...]
    shape: Shape = "objects"
    place: str = ""

    def problem(self) -> str | None:
        """Why the description cannot be drawn, or None when it can."""
        if not self.fields:
            return "a list has at least one field"
        if self.shape == "strings" and len(self.fields) != 1:
            return "a list of strings has exactly one field"
        if self.shape == "keyed" and (len(self.fields) == 1 or self.fields[0].optional):
            return "a keyed list has a key field that is not optional and at least one more"
        if len({field.name for field in self.fields}) != len(self.fields):
            return "the fields of a list have different names"
        return None


class ItemFieldInfo(ApiModel):
    name: str
    label: str
    number: bool
    optional: bool
    example: str


class SettingListInfo(ApiModel):
    """A string setting's value as a list of items, each with its fields."""

    item: str
    """What one item is called, such as "place"."""
    fields: list[ItemFieldInfo]
    shape: Shape
    """strings: a JSON list of strings, the one field's values. objects: a JSON list of
    objects with the fields. keyed: a JSON object keyed by the first field's values, each
    value an object with the other fields."""
    place: str | None
    """The id of the place an item gives, with its fields named in braces; null when an
    item gives no place."""


def list_info(form: SettingList | None) -> SettingListInfo | None:
    if form is None:
        return None
    return SettingListInfo(
        item=form.item,
        fields=[
            ItemFieldInfo(
                name=field.name,
                label=field.label,
                number=field.number,
                optional=field.optional,
                example=field.example,
            )
            for field in form.fields
        ],
        shape=form.shape,
        place=form.place or None,
    )
