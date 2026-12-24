"""Check a model's tool arguments against the tool's JSON Schema before anything is sent to the server.

A deliberately small, bounded validator (no third-party dependency). Enforced keywords: type, enum, const,
properties, required, additionalProperties, patternProperties, propertyNames, minProperties/maxProperties,
dependentRequired, dependentSchemas, dependencies, items (schema or tuple), prefixItems, additionalItems,
minItems/maxItems, uniqueItems, contains/minContains/maxContains, minLength/maxLength, pattern, minimum/maximum,
exclusiveMinimum/exclusiveMaximum, multipleOf, anyOf/oneOf/allOf/not, if/then/else and local "$ref" (#/...).

`pattern` and `patternProperties` use safe_regex (linear time, step-budgeted), never Python's backtracking `re`.
`format` is an annotation (JSON Schema's default) and is not asserted. Standard assertion keywords this validator
cannot evaluate (unevaluatedProperties, unevaluatedItems, $dynamicRef, $recursiveRef, non-local $ref) and
patterns it cannot match safely are reported by schema_support_problem(), which blocks the tool: they are never
silently skipped. Errors name the path and the rule, never echo argument values."""
from __future__ import annotations

import json
import re
from fractions import Fraction
from typing import Any

from .safe_regex import DEFAULT_STEPS, PatternError, TooExpensive, compile_pattern

MAX_ERRORS = 8
MAX_DEPTH = 64
MAX_REFS = 50
UNSUPPORTED_KEYWORDS = ("unevaluatedProperties", "unevaluatedItems", "$dynamicRef", "$recursiveRef")
_SHOWN = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060-\u2069\ufeff]")


def _shown(pattern: str) -> str:
    """A server-supplied pattern as it may appear in an error: no hidden characters, at most 80 characters."""
    p = _SHOWN.sub("", pattern)
    return repr(p if len(p) <= 80 else p[:79] + "…")


def _canon(v: Any) -> str:
    """JSON equality for uniqueItems: 1 == 1.0, but true != 1, and object key order does not matter."""
    def norm(x):
        if isinstance(x, bool) or x is None or isinstance(x, str):
            return x
        if isinstance(x, float) and x.is_integer():
            return int(x)
        if isinstance(x, dict):
            return {k: norm(y) for k, y in x.items()}
        if isinstance(x, list):
            return [norm(y) for y in x]
        return x
    return json.dumps(norm(v), sort_keys=True, default=str)


def _subschemas(schema: dict):
    """(keyword path, subschema) for every place a schema can contain another schema."""
    for key in ("additionalProperties", "propertyNames", "additionalItems", "contains", "not", "if", "then", "else"):
        if isinstance(schema.get(key), (dict, bool)):
            yield key, schema[key]
    if isinstance(schema.get("items"), (dict, bool)):
        yield "items", schema["items"]
    for key in ("items", "prefixItems", "allOf", "anyOf", "oneOf"):
        if isinstance(schema.get(key), list):
            for i, sub in enumerate(schema[key]):
                yield f"{key}/{i}", sub
    for key in ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas", "dependencies"):
        if isinstance(schema.get(key), dict):
            for name, sub in schema[key].items():
                if isinstance(sub, (dict, bool)):
                    yield f"{key}/{name}", sub


def schema_support_problem(schema: Any, _path: str = "#", _depth: int = 0) -> str | None:
    """Why arguments for this schema cannot be fully checked, or None. Walks only schema positions, so a property
    that happens to be called "pattern" is not mistaken for the keyword."""
    if _depth > MAX_DEPTH:
        return "its input schema is nested too deeply to check"
    if not isinstance(schema, dict):
        return None
    for key in UNSUPPORTED_KEYWORDS:
        if key in schema:
            return f"its input schema uses '{key}' (at {_path}), which Vrik cannot check"
    ref = schema.get("$ref")
    if ref is not None and not (isinstance(ref, str) and (ref == "#" or ref.startswith("#/"))):
        return f"its input schema refers to an external or anchor definition (at {_path}), which Vrik cannot check"
    patterns = [("pattern", schema["pattern"])] if "pattern" in schema else []
    if isinstance(schema.get("patternProperties"), dict):
        patterns += [("patternProperties", k) for k in schema["patternProperties"]]
    for key, pattern in patterns:
        try:
            compile_pattern(pattern)
        except PatternError as exc:
            return f"its input schema has a {key} (at {_path}) that Vrik cannot check safely: {exc}"
    for key, sub in _subschemas(schema):
        if problem := schema_support_problem(sub, f"{_path}/{key}", _depth + 1):
            return problem
    return None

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
    def __init__(self, root: dict, budget: list[int] | None = None) -> None:
        self.root, self.errors, self.refs = root, [], 0
        self.budget = budget if budget is not None else [DEFAULT_STEPS]  # regex steps, shared by the whole check

    def matches(self, pattern: Any, text: str, path: str, what: str) -> bool | None:
        """Whether `text` matches; None (with an error recorded) when that cannot be decided safely."""
        try:
            return compile_pattern(pattern).search(text, self.budget)
        except PatternError as exc:
            self.fail(path, f"the tool's schema has a {what} that cannot be checked safely ({exc})")
        except TooExpensive:
            self.fail(path, f"is too long to check against its {what}; send a shorter value")
        return None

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
        sub = _Checker(self.root, self.budget)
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
            if "pattern" in schema and self.matches(schema["pattern"], value, path, "pattern") is False:
                self.fail(path, f"does not match the required pattern {_shown(str(schema['pattern']))}")
        if _TYPES["number"](value):
            for key, test, words in (("minimum", lambda v, m: v >= m, "at least"),
                                     ("maximum", lambda v, m: v <= m, "at most"),
                                     ("exclusiveMinimum", lambda v, m: v > m, "more than"),
                                     ("exclusiveMaximum", lambda v, m: v < m, "less than")):
                lim = schema.get(key)
                if _TYPES["number"](lim) and not test(value, lim):
                    self.fail(path, f"must be {words} {lim}")
            step = schema.get("multipleOf")
            if _TYPES["number"](step) and step > 0:
                try:
                    if Fraction(str(value)) % Fraction(str(step)) != 0:
                        self.fail(path, f"must be a multiple of {step}")
                except (ValueError, ZeroDivisionError, OverflowError):
                    self.fail(path, "is not a finite number")
        if isinstance(value, dict):
            props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
            for name in schema.get("required") or []:
                if isinstance(name, str) and name not in value:
                    self.fail(path, f"missing required property '{name}'")
            for key, words in (("minProperties", "at least"), ("maxProperties", "at most")):
                lim = schema.get(key)
                if isinstance(lim, int) and not isinstance(lim, bool) and \
                        (len(value) < lim if key == "minProperties" else len(value) > lim):
                    self.fail(path, f"must have {words} {lim} properties")
            pprops = schema.get("patternProperties") if isinstance(schema.get("patternProperties"), dict) else {}
            extra = schema.get("additionalProperties", True)
            for k, v in value.items():
                matched = False
                if k in props:
                    matched = True
                    self.check(v, props[k], f"{path}.{k}", depth + 1)
                for pat, sub in pprops.items():
                    hit = self.matches(pat, k, path, "patternProperties pattern")
                    if hit is None:
                        matched = True  # already reported; do not add a misleading "unexpected property"
                    elif hit:
                        matched = True
                        self.check(v, sub, f"{path}.{k}", depth + 1)
                if matched:
                    continue
                if extra is False:
                    self.fail(path, f"unexpected property '{k}'")
                elif isinstance(extra, dict):
                    self.check(v, extra, f"{path}.{k}", depth + 1)
            if "propertyNames" in schema:
                for k in value:
                    if not self.ok(k, schema["propertyNames"], path, depth + 1):
                        self.fail(path, f"property name '{k[:60]}' is not allowed")
            deps = dict(schema.get("dependencies") or {}) if isinstance(schema.get("dependencies"), dict) else {}
            for key in ("dependentRequired", "dependentSchemas"):
                if isinstance(schema.get(key), dict):
                    deps.update(schema[key])
            for trigger, dep in deps.items():
                if trigger not in value:
                    continue
                if isinstance(dep, list):
                    for name in dep:
                        if isinstance(name, str) and name not in value:
                            self.fail(path, f"property '{name}' is required when '{trigger}' is present")
                elif isinstance(dep, (dict, bool)):
                    self.check(value, dep, path, depth + 1)
        if isinstance(value, list):
            if isinstance(schema.get("minItems"), int) and len(value) < schema["minItems"]:
                self.fail(path, f"must have at least {schema['minItems']} items")
            if isinstance(schema.get("maxItems"), int) and len(value) > schema["maxItems"]:
                self.fail(path, f"must have at most {schema['maxItems']} items")
            prefix = schema.get("prefixItems")
            items = schema.get("items")
            if isinstance(items, list):  # draft-07 tuple form
                prefix, rest = items, schema.get("additionalItems", True)
            else:
                prefix, rest = (prefix if isinstance(prefix, list) else []), (items if items is not None else True)
            for i, v in enumerate(value):
                sub = prefix[i] if i < len(prefix) else rest
                if sub is False:
                    self.fail(path, f"must have at most {len(prefix)} items")
                    break
                if isinstance(sub, (dict, bool)):
                    self.check(v, sub, f"{path}[{i}]", depth + 1)
            if schema.get("uniqueItems") is True:
                seen: set[str] = set()
                for i, v in enumerate(value):
                    key = _canon(v)
                    if key in seen:
                        self.fail(f"{path}[{i}]", "duplicates an earlier item (items must be unique)")
                        break
                    seen.add(key)
            if "contains" in schema:
                hits = sum(1 for i, v in enumerate(value) if self.ok(v, schema["contains"], f"{path}[{i}]", depth + 1))
                lo = schema.get("minContains", 1)
                hi = schema.get("maxContains")
                if isinstance(lo, int) and hits < lo:
                    self.fail(path, f"must contain at least {lo} matching item(s)")
                if isinstance(hi, int) and hits > hi:
                    self.fail(path, f"must contain at most {hi} matching item(s)")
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
        if "if" in schema and ("then" in schema or "else" in schema):
            branch = schema.get("then") if self.ok(value, schema["if"], path, depth + 1) else schema.get("else")
            if branch is not None:
                self.check(value, branch, path, depth + 1)


def argument_errors(arguments: Any, schema: Any) -> list[str]:
    """Problems with `arguments` for a tool with this input schema; empty when they are valid."""
    if not isinstance(arguments, dict):
        return ["$: the arguments must be an object"]
    root = schema if isinstance(schema, dict) else {}
    if problem := schema_support_problem(root):  # fail closed: never run with checks that were skipped
        return [f"$: the tool cannot be used because {problem}"]
    checker = _Checker(root)
    checker.check(arguments, {**root, "type": "object"} if root.get("type") is None else root)
    return checker.errors
