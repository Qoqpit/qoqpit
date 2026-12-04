"""The API's published description (OpenRPC with JSON Schema) and its compatibility."""

from typing import Any

from pydantic import TypeAdapter

from qoqpit.kernel.api.events import EVENT
from qoqpit.kernel.api.table import API_VERSION, MethodTable

OPENRPC = "1.3.2"
REF = "#/components/schemas/"

Schema = dict[str, Any]


def openrpc(table: MethodTable) -> Schema:
    """The OpenRPC document of every method and event topic in `table`.

    Event topics and the other notifications the kernel sends, which OpenRPC has no
    place for, are listed under `x-events` and `x-notifications`.
    """
    methods = sorted(table.methods.values(), key=lambda method: method.name)
    topics = sorted(table.topics.values(), key=lambda topic: topic.name)
    notifications = sorted(table.notifications.values(), key=lambda n: n.name)
    inputs: list[tuple[tuple[str, str], Any, TypeAdapter[Any]]] = [
        *((("params", m.name), "validation", TypeAdapter(m.params)) for m in methods),
        *((("result", m.name), "serialization", m.result) for m in methods),
        *((("event", t.name), "serialization", TypeAdapter(t.payload)) for t in topics),
        *((("sent", n.name), "serialization", TypeAdapter(n.params)) for n in notifications),
    ]
    schemas, definitions = TypeAdapter.json_schemas(inputs, ref_template=REF + "{model}")
    components: dict[str, Schema] = definitions.get("$defs", {})

    def params(name: str) -> list[Schema]:
        model = resolve(components, schemas[(("params", name), "validation")])
        required = set(model.get("required", []))
        return [
            {"name": key, "required": key in required, "schema": value}
            for key, value in model.get("properties", {}).items()
        ]

    return {
        "openrpc": OPENRPC,
        "info": {"title": "Qoqpit kernel API", "version": API_VERSION},
        "methods": [
            {
                "name": m.name,
                "summary": m.summary,
                "paramStructure": "by-name",
                "params": params(m.name),
                "result": {
                    "name": "result",
                    "schema": schemas[(("result", m.name), "serialization")],
                },
            }
            for m in methods
        ],
        "components": {"schemas": components},
        "x-events": {
            "notification": EVENT,
            "topics": [
                {
                    "name": t.name,
                    "summary": t.summary,
                    "payload": schemas[(("event", t.name), "serialization")],
                }
                for t in topics
            ],
        },
        "x-notifications": [
            {
                "name": n.name,
                "summary": n.summary,
                "params": schemas[(("sent", n.name), "serialization")],
            }
            for n in notifications
        ],
    }


def resolve(components: dict[str, Schema], schema: Schema) -> Schema:
    while "$ref" in schema:
        schema = components[schema["$ref"].removeprefix(REF)]
    return schema


IGNORED = {"title", "description", "default", "examples"}
"""Annotations, which change no value a schema allows."""


def inline(components: dict[str, Schema], schema: Schema, path: tuple[str, ...] = ()) -> Schema:
    """`schema` with every reference replaced by the schema it names and without annotations.

    A reference back into a schema that is being inlined stays a reference.
    """
    if "$ref" in schema:
        name = schema["$ref"].removeprefix(REF)
        if name in path:
            return {"$ref": name}
        return inline(components, components[name], (*path, name))
    inlined: Schema = {}
    for key, value in schema.items():
        if key in IGNORED:
            continue
        if key == "properties":
            inlined[key] = {name: inline(components, sub, path) for name, sub in value.items()}
        elif isinstance(value, list) and all(isinstance(sub, dict) for sub in value):
            inlined[key] = [inline(components, sub, path) for sub in value]
        elif isinstance(value, dict):
            inlined[key] = inline(components, value, path)
        else:
            inlined[key] = value
    return inlined


STRUCTURE = {"anyOf", "properties", "required", "items"}


def fits(old: Schema, new: Schema, *, output: bool) -> bool:
    """Whether a client written for `old` still works with `new`, both inlined.

    For what clients send (`output` false), `new` has to accept every value `old`
    accepted. For what they receive, every value of `new` has to be one of `old`'s,
    except for added properties, which clients ignore.
    """
    if old == new:
        return True
    if "anyOf" in old or "anyOf" in new:
        olds, news = old.get("anyOf", [old]), new.get("anyOf", [new])
        if output:
            return all(any(fits(o, n, output=output) for o in olds) for n in news)
        return all(any(fits(o, n, output=output) for n in news) for o in olds)
    properties = new.get("properties", {})
    return _same_frame(old, new, output=output) and all(
        key in properties and fits(value, properties[key], output=output)
        for key, value in old.get("properties", {}).items()
    )


def _same_frame(old: Schema, new: Schema, *, output: bool) -> bool:
    """Whether `old` and `new` agree on everything but their properties' own schemas."""
    rest = {key: value for key, value in old.items() if key not in STRUCTURE}
    if rest != {key: value for key, value in new.items() if key not in STRUCTURE}:
        return False
    if ("items" in old) != ("items" in new):
        return False
    if "items" in old and not fits(old["items"], new["items"], output=output):
        return False
    old_required, new_required = set(old.get("required", [])), set(new.get("required", []))
    return old_required <= new_required if output else new_required <= old_required


def _params_object(method: Schema) -> Schema:
    return {
        "type": "object",
        "properties": {param["name"]: param["schema"] for param in method["params"]},
        "required": [param["name"] for param in method["params"] if param["required"]],
    }


def breaking_changes(released: Schema, current: Schema) -> list[str]:
    """What in `current` breaks a client written against `released`. Additions do not."""
    old_components = released.get("components", {}).get("schemas", {})
    new_components = current.get("components", {}).get("schemas", {})

    def compatible(old: Schema, new: Schema, *, output: bool) -> bool:
        return fits(inline(old_components, old), inline(new_components, new), output=output)

    problems: list[str] = []
    methods = {method["name"]: method for method in current["methods"]}
    for old in released["methods"]:
        new = methods.get(old["name"])
        if new is None:
            problems.append(f"method {old['name']} was removed")
            continue
        if not compatible(_params_object(old), _params_object(new), output=False):
            problems.append(f"method {old['name']} no longer accepts the params it accepted")
        if not compatible(old["result"]["schema"], new["result"]["schema"], output=True):
            problems.append(f"method {old['name']} changed its result")
    sent = (
        ("event topic", "payload", released["x-events"]["topics"], current["x-events"]["topics"]),
        (
            "notification",
            "params",
            released.get("x-notifications", []),
            current.get("x-notifications", []),
        ),
    )
    for what, key, olds, news in sent:
        by_name = {new["name"]: new for new in news}
        for old in olds:
            new = by_name.get(old["name"])
            if new is None:
                problems.append(f"{what} {old['name']} was removed")
            elif not compatible(old[key], new[key], output=True):
                problems.append(f"{what} {old['name']} changed its {key}")
    return problems
