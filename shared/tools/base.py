"""Tool registry: @tool decorator + get_tools()/dispatch().

Every tool declares a strict JSON Schema for its input (and optionally its output) and returns a dict.
dispatch() validates the arguments, injects `ctx` if the function declares it (never part of the schema)
and ALWAYS returns a JSON string: {"ok": true, ...} or {"ok": false, "error": {"code", "message"}}.

Requires: pip install jsonschema
"""
import inspect
import json
import os
from copy import deepcopy
from typing import Callable

from jsonschema import Draft202012Validator

SEND_STRICT_FLAG = True  # adds "strict": true to each function spec; set False if your LLM provider rejects it
VALIDATE_OUTPUT = bool(os.environ.get("TOOLS_VALIDATE_OUTPUT"))  # dev aid: check results against OUTPUT schema

_REGISTRY: dict = {}


# ---------- structured errors ----------

class ToolError(Exception):
    """Expected failure with a machine-readable code; dispatch() turns it into an error result."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def first_line(e: BaseException) -> str:
    return (str(e).splitlines() or [type(e).__name__])[0]


def error_result(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


ERROR_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean", "const": False},
        "error": {
            "type": "object",
            "properties": {"code": {"type": "string"}, "message": {"type": "string"}},
            "required": ["code", "message"],
            "additionalProperties": False,
        },
    },
    "required": ["ok", "error"],
    "additionalProperties": False,
}


# ---------- schema helpers (they only build plain JSON Schema dicts) ----------

def obj(properties: dict) -> dict:
    """Strict object schema: every property required, no extras. Optional values use ["type", "null"]."""
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


_PRIMITIVE = (str, int, float, bool, type(None))
_SUBSCHEMA_KEYS = ("items", "additionalItems", "contains", "not", "if", "then", "else")
_SUBSCHEMA_MAPS = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")
_SUBSCHEMA_LISTS = ("oneOf", "anyOf", "allOf", "prefixItems")


def strict_schema(schema: dict, path: str = "(root)", root: bool = True) -> dict:
    """Returns a normalized deep copy: the root must be an object schema, every object schema gets
    additionalProperties: false, and every enum may only hold primitive values (no objects / arrays)."""
    if not isinstance(schema, dict):
        raise ValueError(f"{path}: schema must be a JSON object")
    out = dict(schema)
    t = out.get("type")
    if root and t != "object":
        raise ValueError("tool input schema: the root must have type 'object'")
    if t == "object" or (isinstance(t, list) and "object" in t) or "properties" in out:
        out["additionalProperties"] = False
    if "enum" in out:
        values = out["enum"]
        if not isinstance(values, list) or not all(isinstance(v, _PRIMITIVE) for v in values):
            raise ValueError(f"{path}: enum must be a list of primitive values (string, number, boolean or null)")
    for key in _SUBSCHEMA_KEYS:
        if isinstance(out.get(key), dict):
            out[key] = strict_schema(out[key], f"{path}/{key}", False)
    for key in _SUBSCHEMA_MAPS:
        if isinstance(out.get(key), dict):
            out[key] = {k: strict_schema(v, f"{path}/{key}/{k}", False) if isinstance(v, dict) else v
                        for k, v in out[key].items()}
    for key in _SUBSCHEMA_LISTS:
        if isinstance(out.get(key), list):
            out[key] = [strict_schema(v, f"{path}/{key}/{i}", False) if isinstance(v, dict) else v
                        for i, v in enumerate(out[key])]
    return out


def with_error(success_schema: dict) -> dict:
    """A tool result is oneOf [success schema, ERROR_SCHEMA]."""
    return {"oneOf": [success_schema, ERROR_SCHEMA]}


def ok_schema(properties: dict) -> dict:
    """Output schema whose success object is {"ok": true, **properties}."""
    return with_error(obj({"ok": {"type": "boolean", "const": True}, **properties}))


# ---------- registry ----------

def tool(name: str, description: str, input_schema: dict, output_schema: dict | None = None,
         owner_args: tuple = ()) -> Callable:
    """Register a function as an LLM tool. `input_schema` is a full JSON Schema object (see obj()).
    It is normalized with strict_schema(): root object, additionalProperties false, primitive enums.
    `owner_args` names nullable parameters the model only sees in owner turns (e.g. a customer id): get_tools(customer=True)
    removes them from the schema, and dispatch() fills them with null, so a customer turn can never aim a tool elsewhere."""
    input_schema = strict_schema(input_schema)
    Draft202012Validator.check_schema(input_schema)
    if output_schema is not None:
        Draft202012Validator.check_schema(output_schema)
    spec = {"name": name, "description": description, "parameters": input_schema}
    if SEND_STRICT_FLAG:
        spec["strict"] = True

    def deco(fn: Callable) -> Callable:
        _REGISTRY[name] = {
            "fn": fn,
            "params": set(inspect.signature(fn).parameters),
            "schema": {"type": "function", "function": spec},
            "owner_args": tuple(owner_args),
            "input_schema": input_schema,
            "output_schema": output_schema,
            "in": Draft202012Validator(input_schema),
            "out": Draft202012Validator(output_schema) if output_schema is not None else None,
        }
        return fn

    return deco


def _without(spec: dict, hidden: tuple) -> dict:
    """Copy of a tool spec with `hidden` parameters removed from properties and required."""
    out = {**spec, "function": dict(spec["function"])}
    params = dict(out["function"]["parameters"])
    params["properties"] = {k: v for k, v in params.get("properties", {}).items() if k not in hidden}
    params["required"] = [k for k in params.get("required", []) if k not in hidden]
    out["function"]["parameters"] = params
    return out


_TOOL_HINTS = {
    "csv_read_rows": "Search/page products/orders.",
    "get_customer_memory": "Customer memory.",
    "get_recent_chats": "Chat history; 0=all.",
    "update_customer_memory": "Save facts; no discounts.",
    "set_customer_terms": "Owner discount.",
    "find_customer": "Owner lookup.",
    "fb_get_status": "Customer activity.",
    "fb_get_feed": "Owner-only feed.",
    "fb_get_comments": "Owner-only comments.",
    "fb_create_post": "Approved public post.",
    "fb_comment": "Approved public comment.",
    "fb_read_rules": "Business rules.",
    "fb_send_image": "Send product image.",
    "fb_send_reply": "Extra message.",
    "place_order": "Confirmed order only.",
    "fb_set_order_status": "Owner status update.",
    "run_command": "Shell command.",
    "large_open": "Chunk large files.",
    "large_read": "Read chunk.",
    "large_note": "Save chunk note.",
    "large_merge": "Merge notes.",
    "ocr": "Read image/PDF.",
    "scrape_url": "Fetch URL.",
    "searchcontent": "Search cached text.",
    "list_skills": "List skills.",
    "read_skill": "Read skill.",
    "websearch": "Google search.",
}

_MODEL_OMIT = {"description", "title", "minimum", "maximum", "minLength", "maxLength", "pattern", "const"}


def _model_value(value):
    if isinstance(value, dict):
        return {k: _model_value(v) for k, v in value.items() if k not in _MODEL_OMIT}
    if isinstance(value, list):
        return [_model_value(v) for v in value]
    return value


def _model_tool(spec):
    out = deepcopy(spec)
    fn = out["function"]
    fn["description"] = _TOOL_HINTS.get(fn["name"], "")
    fn["parameters"] = _model_value(fn["parameters"])
    return out


def get_tools(names=None, customer: bool = False) -> list:
    """Compact model-facing schemas; full input validation remains unchanged in dispatch()."""
    specs = []
    for n, t in _REGISTRY.items():
        if names is not None and n not in names:
            continue
        spec = _without(t["schema"], t["owner_args"]) if customer and t["owner_args"] else t["schema"]
        specs.append(_model_tool(spec))
    return specs


def get_output_schemas(names=None) -> dict:
    return {n: t["output_schema"] for n, t in _REGISTRY.items()
            if t["output_schema"] is not None and (names is None or n in names)}


def _allows_null(prop: dict) -> bool:
    t = prop.get("type")
    return t == "null" or (isinstance(t, list) and "null" in t)


def _fmt(errors) -> str:
    return "; ".join(f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in errors[:5])


def _dump(result) -> str:
    if isinstance(result, str):  # legacy tools that still return text
        return result
    if isinstance(result, (dict, list)):
        return json.dumps(result, ensure_ascii=False)
    return str(result)


def dispatch(name: str, args: dict, ctx=None) -> str:
    t = _REGISTRY.get(name)
    if not t:
        return _dump(error_result("unknown_tool", f"unknown tool '{name}'"))
    if args is not None and not isinstance(args, dict):
        return _dump(error_result("invalid_arguments", "arguments must be a JSON object"))

    kwargs = dict(args or {})
    kwargs.pop("ctx", None)
    for key, prop in t["input_schema"].get("properties", {}).items():  # omitted nullable arg == null
        if key not in kwargs and _allows_null(prop):
            kwargs[key] = None

    errors = sorted(t["in"].iter_errors(kwargs), key=lambda e: [str(p) for p in e.path])
    if errors:
        return _dump(error_result("invalid_arguments", f"bad arguments for {name}: {_fmt(errors)}"))

    if "ctx" in t["params"]:
        kwargs["ctx"] = ctx
    try:
        result = t["fn"](**kwargs)
    except ToolError as e:
        result = error_result(e.code, e.message)
    except Exception as e:
        result = error_result("internal_error", first_line(e))

    if VALIDATE_OUTPUT and t["out"] is not None and isinstance(result, dict):
        errs = sorted(t["out"].iter_errors(result), key=lambda e: [str(p) for p in e.path])
        if errs:
            result = error_result("invalid_output", f"{name} returned a result that violates its schema: {_fmt(errs)}")
    return _dump(result)
