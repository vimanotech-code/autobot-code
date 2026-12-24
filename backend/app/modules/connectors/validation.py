"""Check a model's tool arguments against the tool's JSON Schema before anything is sent to the server.

A deliberately small, bounded validator (no third-party dependency) for the keywords MCP tool schemas use:
type, enum, const, properties, required, additionalProperties, items, minItems/maxItems, minLength/maxLength,
minimum/maximum, exclusiveMinimum/exclusiveMaximum, anyOf/oneOf/allOf/not and local "$ref" (#/...).
Other keywords (format, pattern, dependencies, ...) are not enforced: `pattern` in particular is skipped so a
server-supplied regular expression can never stall Autobot. Errors name the path and the rule, never echo values."""
from __future__ import annotations

from typing import Any

MAX_ERRORS = 8
MAX_DEPTH = 64
MAX_REFS = 50

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "integer": lambda v: (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, float) and v.is_integer()),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
}


class _Checker:
    def __init__(self, root: dict) -> None:
        self.root, self.errors, self.refs = root, [], 0

    def fail(self, path: str, msg: str) -> None:
        if len(self.errors) < MAX_ERRORS:
            self.errors.append(f"{path}: {msg}")

    def resolve(self, ref: str) -> Any:
        self.refs += 1
        if self.refs > MAX_REFS or not ref.startswith("#"):
            return None
        node: Any = self.root
        for part in [p for p in ref[1:].split("/") if p]:
            part = part.replace("~1", "/").replace("~0", "~")
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        return node

    def ok(self, value: Any, schema: Any, path: str, depth: int) -> bool:
        """Validate without recording errors (for anyOf/oneOf/not)."""
        sub = _Checker(self.root)
        sub.refs = self.refs
        sub.check(value, schema, path, depth)
        self.refs = sub.refs
        return not sub.errors

    def check(self, value: Any, schema: Any, path: str = "$", depth: int = 0) -> None:
        if len(self.errors) >= MAX_ERRORS:
            return
        if depth > MAX_DEPTH:
            return self.fail(path, "nested too deeply")
        if schema is True or schema is None or schema == {}:
            return
        if schema is False:
            return self.fail(path, "no value is allowed here")
        if not isinstance(schema, dict):
            return
        if isinstance(schema.get("$ref"), str):
            target = self.resolve(schema["$ref"])
            if target is None:
                return self.fail(path, "the schema refers to a definition that does not exist")
            self.check(value, target, path, depth + 1)
        t = schema.get("type")
        if t is not None:
            types = t if isinstance(t, list) else [t]
            if not any(_TYPES.get(x, lambda v: True)(value) for x in types):
                return self.fail(path, f"expected {' or '.join(map(str, types))}")
        if "enum" in schema and isinstance(schema["enum"], list) and value not in schema["enum"]:
            allowed = ", ".join(repr(x) for x in schema["enum"][:10]) + (", …" if len(schema["enum"]) > 10 else "")
            self.fail(path, f"must be one of {allowed}")
        if "const" in schema and value != schema["const"]:
            self.fail(path, f"must be {schema['const']!r}")
        if isinstance(value, str):
            if isinstance(schema.get("minLength"), int) and len(value) < schema["minLength"]:
                self.fail(path, f"must be at least {schema['minLength']} characters")
            if isinstance(schema.get("maxLength"), int) and len(value) > schema["maxLength"]:
                self.fail(path, f"must be at most {schema['maxLength']} characters")
        if _TYPES["number"](value):
            for key, test, words in (("minimum", lambda v, m: v >= m, "at least"),
                                     ("maximum", lambda v, m: v <= m, "at most"),
                                     ("exclusiveMinimum", lambda v, m: v > m, "more than"),
                                     ("exclusiveMaximum", lambda v, m: v < m, "less than")):
                lim = schema.get(key)
                if _TYPES["number"](lim) and not test(value, lim):
                    self.fail(path, f"must be {words} {lim}")
        if isinstance(value, dict):
            props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
            for name in schema.get("required") or []:
                if isinstance(name, str) and name not in value:
                    self.fail(path, f"missing required property '{name}'")
            extra = schema.get("additionalProperties", True)
            for k, v in value.items():
                if k in props:
                    self.check(v, props[k], f"{path}.{k}", depth + 1)
                elif extra is False:
                    self.fail(path, f"unexpected property '{k}'")
                elif isinstance(extra, dict):
                    self.check(v, extra, f"{path}.{k}", depth + 1)
        if isinstance(value, list):
            if isinstance(schema.get("minItems"), int) and len(value) < schema["minItems"]:
                self.fail(path, f"must have at least {schema['minItems']} items")
            if isinstance(schema.get("maxItems"), int) and len(value) > schema["maxItems"]:
                self.fail(path, f"must have at most {schema['maxItems']} items")
            items = schema.get("items")
            if isinstance(items, (dict, bool)):
                for i, v in enumerate(value):
                    self.check(v, items, f"{path}[{i}]", depth + 1)
        for sub in schema.get("allOf") or []:
            self.check(value, sub, path, depth + 1)
        if isinstance(schema.get("anyOf"), list) and schema["anyOf"] and \
                not any(self.ok(value, s, path, depth + 1) for s in schema["anyOf"]):
            self.fail(path, "does not match any allowed form")
        if isinstance(schema.get("oneOf"), list) and schema["oneOf"]:
            hits = sum(1 for s in schema["oneOf"] if self.ok(value, s, path, depth + 1))
            if hits != 1:
                self.fail(path, "must match exactly one allowed form")
        if "not" in schema and self.ok(value, schema["not"], path, depth + 1):
            self.fail(path, "matches a form that is not allowed")


def argument_errors(arguments: Any, schema: Any) -> list[str]:
    """Problems with `arguments` for a tool with this input schema; empty when they are valid."""
    if not isinstance(arguments, dict):
        return ["$: the arguments must be an object"]
    root = schema if isinstance(schema, dict) else {}
    checker = _Checker(root)
    checker.check(arguments, {**root, "type": "object"} if root.get("type") is None else root)
    return checker.errors
