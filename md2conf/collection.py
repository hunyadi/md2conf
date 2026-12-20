"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Protocol, TypeVar

from .metadata import ConfluencePageMetadata

K = TypeVar("K")
V = TypeVar("V")
V_co = TypeVar("V_co", covariant=True)


class ReadOnlyKeyValueCollection(Protocol[K, V_co]):
    """Read-only typing interface; underlying collections may still be modified."""

    def __len__(self) -> int: ...

    def __contains__(self, key: K) -> bool: ...

    def get(self, key: K) -> V_co | None: ...

    def items(self) -> Iterable[tuple[K, V_co]]: ...


class MutableKeyValueCollection(ReadOnlyKeyValueCollection[K, V], Protocol):
    """Mutable typing interface for key-value collections."""

    def add(self, key: K, data: V) -> None: ...


class KeyValueCollection(MutableKeyValueCollection[K, V]):
    _collection: dict[K, V]

    def __init__(self, items: Mapping[K, V] | None = None) -> None:
        if items is not None:
            self._collection = dict(items)
        else:
            self._collection = {}

    def __len__(self) -> int:
        return len(self._collection)

    def __contains__(self, key: K) -> bool:
        return key in self._collection

    def add(self, key: K, data: V) -> None:
        self._collection[key] = data

    def get(self, key: K) -> V | None:
        return self._collection.get(key)

    def items(self) -> Iterable[tuple[K, V]]:
        return self._collection.items()

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}({self._collection!r})"


ReadOnlyConfluencePageCollection = ReadOnlyKeyValueCollection[Path, ConfluencePageMetadata]


class ConfluencePageCollection(KeyValueCollection[Path, ConfluencePageMetadata]):
    """
    Maps file system absolute paths to Confluence page metadata.
    """

    ...


ReadOnlyConfluenceUserCollection = ReadOnlyKeyValueCollection[str, str]


class ConfluenceUserCollection(KeyValueCollection[str, str]):
    """
    Maps Confluence user email addresses to their account ID.
    """

    ...
