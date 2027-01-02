"""Compiled schemas are reused without skipping any argument check."""

import jsonschema
import pytest

from dodaios.live.schema_validation import _compiled, validate_arguments


@pytest.fixture(autouse=True)
def clear_cache():
    _compiled.cache_clear()
    yield
    _compiled.cache_clear()


def test_schema_compiles_once_but_every_call_is_checked():
    schema = {"type": "integer", "minimum": 2}
    for _ in range(3):
        validate_arguments(3, schema)
        with pytest.raises(jsonschema.ValidationError):
            validate_arguments(1, schema)
    assert _compiled.cache_info().misses == 1


def test_in_place_schema_change_is_seen_at_once():
    schema = {"type": "integer", "minimum": 2}
    validate_arguments(3, schema)
    schema["minimum"] = 4
    with pytest.raises(jsonschema.ValidationError):
        validate_arguments(3, schema)


@pytest.mark.parametrize(
    ("schema", "value"),
    [
        ({"const": float("inf")}, float("inf")),
        ({"const": {1: "x"}}, {1: "x"}),
        ({"const": (1, 2)}, (1, 2)),
        ({"$defs": {"n": {"type": "integer"}}, "$ref": "#/$defs/n"}, 1),
    ],
)
def test_schemas_json_cannot_carry_use_the_original_validator(schema, value):
    validate_arguments(value, schema)
    assert _compiled.cache_info().currsize == 0


@pytest.mark.parametrize(
    ("schema", "value", "error"),
    [
        ({"type": "nonexistent"}, {}, jsonschema.SchemaError),
        (
            {"anyOf": [{"type": "integer"}, {"type": "array", "items": {"type": "number"}}]},
            ["invalid"],
            jsonschema.ValidationError,
        ),
    ],
)
def test_errors_match_the_original_validator(schema, value, error):
    with pytest.raises(error) as original:
        jsonschema.validate(value, schema)
    with pytest.raises(error) as cached:
        validate_arguments(value, schema)
    assert cached.value.message == original.value.message
    assert list(cached.value.path) == list(original.value.path)
