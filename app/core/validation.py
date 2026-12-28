"""Turns validation errors into plain-language messages beside a field (UI-4)."""

from typing import Any


def explain(error: dict[str, Any]) -> dict[str, str]:
    """The field in the JSON body and a sentence a user can act on."""
    path = [part for part in error["loc"] if part not in ("body", "query", "path")]
    return {"field": ".".join(map(str, _without_layer_type(path))), "message": _message(error)}


def _without_layer_type(path: list[str | int]) -> list[str | int]:
    """Pydantic names the type of a layer after its position. The JSON body has no such level."""
    if "layers" in path:
        after = path.index("layers") + 2
        return path[:after] + path[after + 1 :]
    return path


def _message(error: dict[str, Any]) -> str:
    context = error.get("ctx", {})
    match error["type"]:
        case "missing":
            return "This field is required."
        case "string_too_short":
            minimum = context["min_length"]
            return (
                "This field is required." if minimum == 1 else f"Use at least {minimum} characters."
            )
        case "string_too_long":
            return f"Use at most {context['max_length']} characters."
        case "greater_than_equal":
            return f"Enter {context['ge']} or more."
        case "less_than_equal":
            return f"Enter {context['le']} or less."
        case "enum" | "literal_error":
            return "Choose one of the listed values."
        case "too_short":
            minimum = context["min_length"]
            return "Choose at least one." if minimum == 1 else f"Choose at least {minimum}."
        case "too_long":
            return f"Choose at most {context['max_length']}."
        case "string_pattern_mismatch":
            return "This value does not have the expected format."
        case "union_tag_invalid" | "union_tag_not_found":
            return "This kind of layer does not exist."
        case "extra_forbidden":
            return "This field is not accepted."
        case "json_invalid":
            return "The request is not valid JSON."
        case "value_error":
            return str(error["msg"]).removeprefix("Value error, ")
        case kind if kind.startswith(("int", "float", "decimal")):
            return "Enter a number."
        case kind if kind.startswith("bool"):
            return "Choose yes or no."
        case kind if kind.startswith("uuid"):
            return "Choose an item from the list."
        case kind if kind.startswith("date"):
            return "Enter a date as YYYY-MM-DD."
        case _:
            return "Check this value."
