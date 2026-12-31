"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import dataclasses
import json
import logging
import unittest
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from unittest.mock import patch

from md2conf.api_types import (
    ConfluenceChildProperties,
    ConfluenceContentType,
    ConfluenceIdentifiedLabel,
    ConfluenceLabel,
    ConfluenceParentType,
    ConfluenceStatus,
    ConfluenceTypedID,
)
from md2conf.api_v2 import ConfluenceSessionV2
from md2conf.attachment import attachment_name
from md2conf.coalesce import coalesce_dataclass, coalesce_json
from md2conf.formatting import display_width
from md2conf.latex import LATEX_ENABLED, render_latex
from md2conf.png import extract_png_dimensions, remove_png_chunks
from md2conf.reflection import get_nested_types
from md2conf.serializer import JsonType, json_to_object, object_to_json, object_to_json_payload
from tests.utility import TypedTestCase

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(funcName)s [%(lineno)d] - %(message)s",
)


class _X:
    pass


class _Y:
    pass


class _A:
    boolean: bool
    list_of_int: list[int]
    set_of_complex: set[complex]
    optional: _X | None
    union: datetime | _Y | None
    literal: Literal["a", "b", "c"]


class _B:
    a: dict[str, _A]


class _C:
    b: _B


class TestUnit(TypedTestCase):
    "Simple unit tests without set-up or tear-down requirements."

    def test_reflection(self) -> None:
        self.assertCountEqual(get_nested_types([_C]), [_A, _B, _C, _X, _Y, bool, complex, datetime, int, str])

    def test_datetime(self) -> None:
        self.assertEqual(object_to_json_payload(json_to_object(datetime, "2004-03-01T23:59:59Z")), b'"2004-03-01T23:59:59+00:00"')

    def test_json_payload(self) -> None:
        @dataclass
        class Payload:
            title: str
            created: datetime
            values: list[int | None]

        payload = Payload("caf\u00e9", datetime.fromisoformat("2004-03-01T23:59:59+00:00"), [1, None])
        expected: dict[str, JsonType] = {"title": "caf\u00e9", "created": "2004-03-01T23:59:59+00:00", "values": [1, None]}
        self.assertEqual(object_to_json(payload), expected)
        serialized = object_to_json_payload(payload)
        self.assertEqual(serialized, b'{"title":"caf\xc3\xa9","created":"2004-03-01T23:59:59+00:00","values":[1,null]}')
        self.assertEqual(json.loads(serialized), expected)
        self.assertEqual(json_to_object(Payload, expected), payload)

        with self.assertRaises(ValueError):
            object_to_json_payload(float("nan"))

    def test_child_properties_without_space_id(self) -> None:
        """Direct-child responses can omit the optional space ID."""

        child = json_to_object(
            ConfluenceChildProperties,
            {
                "id": "12345",
                "status": "current",
                "title": "Product Guides",
                "type": "folder",
                "childPosition": 0,
            },
        )
        self.assertEqual(child.id, "12345")
        self.assertEqual(child.status, ConfluenceStatus.CURRENT)
        self.assertEqual(child.type, ConfluenceContentType.FOLDER)
        self.assertIsNone(child.spaceId)

    def test_typed_id_rejects_wrong_content_type(self) -> None:
        page_id = ConfluenceTypedID("12345", ConfluenceContentType.PAGE)
        folder_id = ConfluenceTypedID("67890", ConfluenceContentType.FOLDER)

        self.assertEqual(page_id.page_id, "12345")
        self.assertEqual(folder_id.folder_id, "67890")
        with self.assertRaises(ValueError):
            _ = page_id.folder_id
        with self.assertRaises(ValueError):
            _ = folder_id.page_id

    def test_parent_type_is_content_type_alias(self) -> None:
        self.assertIs(ConfluenceParentType, ConfluenceContentType)

    def test_update_labels_ignores_case(self) -> None:
        "Checks if labels with uppercase letters are kept when Confluence returns them in lowercase."

        session = ConfluenceSessionV2.__new__(ConfluenceSessionV2)
        stored = [ConfluenceIdentifiedLabel(id="1", name="architecture", prefix="global")]
        with (
            patch.object(session, "get_labels", return_value=stored),
            patch.object(session, "add_labels") as add_labels,
            patch.object(session, "remove_labels") as remove_labels,
        ):
            session.update_labels("PAGE_ID", [ConfluenceLabel(name="Architecture", prefix="global")])
            add_labels.assert_not_called()
            remove_labels.assert_not_called()

            session.update_labels("PAGE_ID", [ConfluenceLabel(name="Design", prefix="global")])
            add_labels.assert_called_once_with("PAGE_ID", [ConfluenceLabel(name="design", prefix="global")])
            remove_labels.assert_called_once_with("PAGE_ID", [ConfluenceLabel(name="architecture", prefix="global")])

    def test_attachment(self) -> None:
        self.assertEqual(attachment_name("image"), "image")
        self.assertEqual(attachment_name("a.png"), "a.png")
        self.assertEqual(attachment_name("a/b.png"), "a_b.png")
        self.assertEqual(attachment_name("../a.png"), "PAR_a.png")
        with self.assertRaises(ValueError):
            _ = attachment_name("/path/to/image.png")

    def test_coalesce_dataclass(self) -> None:
        @dataclass(frozen=True)
        class A:
            s: str | None = None
            i: int | None = None

        @dataclass(frozen=True)
        class B:
            a: A = dataclasses.field(default_factory=A)
            i: int | None = None

        self.assertEqual(coalesce_dataclass(B(), B(a=A("a"))), B(a=A("a")))
        self.assertEqual(coalesce_dataclass(B(a=A("a")), B()), B(a=A("a")))
        self.assertEqual(coalesce_dataclass(B(a=A("a")), B(i=2)), B(a=A("a"), i=2))
        self.assertEqual(coalesce_dataclass(B(a=A("a")), B(a=A("a", 1))), B(a=A("a", 1)))
        self.assertEqual(coalesce_dataclass(B(a=A("a", 1)), B(a=A("a", 2))), B(a=A("a", 1)))
        self.assertEqual(coalesce_dataclass(B(a=A("a", 1)), B(i=2)), B(a=A("a", 1), i=2))
        self.assertEqual(coalesce_dataclass(B(i=2), B(i=3)), B(i=2))
        self.assertEqual(coalesce_dataclass(B(i=2), B(a=A("a", 1))), B(a=A("a", 1), i=2))

    def test_coalesce_json(self) -> None:
        target: dict[str, JsonType] = {"name": "Laura", "country": None, "settings": {"theme": None, "notifications": True}}
        source: dict[str, JsonType] = {"age": 32, "country": "Hungary", "settings": {"theme": "dark", "notifications": False, "language": "en"}}
        merged: dict[str, JsonType] = {"name": "Laura", "age": 32, "country": "Hungary", "settings": {"theme": "dark", "notifications": True, "language": "en"}}
        self.assertEqual(coalesce_json(target, source), merged)

    @unittest.skipUnless(LATEX_ENABLED, "matplotlib not installed")
    def test_formula(self) -> None:
        data = render_latex(r"\vec{\nabla}\times\vec{H}=\vec{J}+\dfrac{\partial\vec{D}}{\partial t}")  # spellchecker: disable-line
        width, height = extract_png_dimensions(data=data)
        self.assertGreater(width, 0)
        self.assertGreater(height, 0)

        data = render_latex(
            r"\underset{S}{\int\int}\ "
            r"\vec{\nabla}\times\vec{B}\cdot "  # spellchecker: disable-line
            r"d\vec{S}=\underset{C}{\oint}\ "
            r"\vec{B}\cdot d\vec{l}"
        )
        width, height = extract_png_dimensions(data=data)
        self.assertGreater(width, 0)
        self.assertGreater(height, 0)

        self.assertIn(b"pHYs", data)
        data = remove_png_chunks(["pHYs"], source_data=data)
        self.assertNotIn(b"pHYs", data)

    def test_calculate_display_width_no_constraint(self) -> None:
        "Test that no constraint is applied when max_image_width is None."

        self.assertIsNone(display_width(width=None, max_width=None))
        self.assertIsNone(display_width(width=100, max_width=None))
        self.assertIsNone(display_width(width=1000, max_width=None))

    def test_calculate_display_width_within_limit(self) -> None:
        "Test that no constraint is applied when image is within max_image_width."

        self.assertIsNone(display_width(width=100, max_width=800))
        self.assertIsNone(display_width(width=800, max_width=800))

    def test_calculate_display_width_exceeds_limit(self) -> None:
        "Test that constraint is applied when image exceeds max_image_width."

        self.assertEqual(display_width(width=801, max_width=800), 800)
        self.assertEqual(display_width(width=1200, max_width=800), 800)
        self.assertEqual(display_width(width=2000, max_width=800), 800)

    def test_calculate_display_width_none_natural(self) -> None:
        "Test that None is returned when natural_width is None."

        self.assertIsNone(display_width(width=None, max_width=800))


if __name__ == "__main__":
    unittest.main()
