"""Reuse compiled tool schemas; every call's arguments are still checked."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

_MAX_SCHEMA_CHARS = 64 * 1024


@lru_cache(maxsize=128)
def _compiled(schema_json: str) -> Any:
    from jsonschema.validators import validator_for  # type: ignore[import-untyped]

    schema = json.loads(schema_json)
    validator = validator_for(schema)
    validator.check_schema(schema)
    return validator(schema)


def validate_arguments(arguments: Any, schema: Any) -> None:
    """``jsonschema.validate`` without re-checking an unchanged schema on every call.

    The schema's content is the cache key, so an in-place change is seen at once.
    A schema that JSON cannot carry unchanged, a very large one, or one with
    references goes through the original validator.
    """
    import jsonschema  # type: ignore[import-untyped]

    try:
        encoded = json.dumps(schema, allow_nan=False)
        cacheable = (
            len(encoded) <= _MAX_SCHEMA_CHARS
            and "Ref\"" not in encoded
            and "$ref\"" not in encoded
            and json.loads(encoded) == schema
        )
    except (TypeError, ValueError):  # Not JSON: the original validator decides.
        cacheable = False
    if not cacheable:
        jsonschema.validate(arguments, schema)
        return
    error = jsonschema.exceptions.best_match(_compiled(encoded).iter_errors(arguments))
    if error is not None:
        raise error
