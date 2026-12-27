"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import sys
from datetime import datetime, timezone
from typing import Final, NewType, TypeVar, cast

from cattrs.preconf.json import JsonConverter, make_converter  # spellchecker: disable-line

JsonType = None | bool | int | float | str | dict[str, "JsonType"] | list["JsonType"]
JsonComposite = dict[str, "JsonType"] | list["JsonType"]

T = TypeVar("T")

UnixTimestamp = NewType("UnixTimestamp", datetime)
"Date and time transmitted as a UNIX timestamp in milliseconds rather than an ISO-8601 string."


_converter: Final[JsonConverter] = make_converter(forbid_extra_keys=False)


if sys.version_info < (3, 11):

    @_converter.register_structure_hook
    def datetime_structure_hook(value: str, cls: type[datetime]) -> datetime:
        if value.endswith("Z"):
            # fromisoformat() prior to Python version 3.11 does not support military time zones like "Zulu" for UTC
            value = f"{value[:-1]}+00:00"
        return datetime.fromisoformat(value)


@_converter.register_structure_hook
def json_type_structure_hook(value: JsonType, cls: type[JsonType]) -> JsonType:
    return value


@_converter.register_structure_hook
def json_composite_structure_hook(value: JsonComposite, cls: type[JsonComposite]) -> JsonComposite:
    return value


@_converter.register_structure_hook
def unix_timestamp_structure_hook(value: int, cls: type) -> UnixTimestamp:
    dt = datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    print(dt)
    return UnixTimestamp(dt)


@_converter.register_unstructure_hook
def unix_timestamp_unstructure_hook(value: UnixTimestamp) -> int:
    return int(value.timestamp() * 1000)


def json_to_object(typ: type[T], data: JsonType) -> T:
    """
    Converts a raw JSON object to a structured object, validating input data.

    :param typ: Target structured type.
    :param data: Source data as a JSON object.
    :returns: A valid object instance of the expected type.
    """

    return _converter.structure(data, typ)


def object_to_json(data: object) -> JsonType:
    """
    Converts a structured object to a JSON object, ready to be serialized to a JSON string.

    :param data: Python object to convert to a JSON object.
    :returns: JSON object, ready to be serialized to a JSON encoded in UTF-8.
    """

    return cast(JsonType, _converter.unstructure(data))


def object_to_json_payload(data: object) -> bytes:
    """
    Converts a structured object to a JSON string encoded in UTF-8.

    :param data: Object to convert to a JSON string.
    :returns: JSON string encoded in UTF-8.
    """

    return _converter.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
