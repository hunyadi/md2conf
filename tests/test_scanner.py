"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import logging
import unittest
from pathlib import Path
from typing import Final

from cattrs import BaseValidationError

from md2conf.compatibility import override
from md2conf.mermaid.scanner import MermaidScanner
from md2conf.scanner import Scanner
from tests.utility import TypedTestCase

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(funcName)s [%(lineno)d] - %(message)s",
)

_ID_ONLY: Final[str] = """# Title

Text

<!-- confluence-page-id: 1234 -->
"""

_ID_SPACE_TITLE: Final[str] = """---
{ "title": "🏠 árvíztűrő tükörfúrógép" }
---

<!-- confluence-page-id: 1234567 -->
<!-- confluence-space-key: ~hunyadi -->

# Title

Text
"""

_BLANK_DOCUMENT_FRONTMATTER: Final[str] = """---
title: "Blank document"
---"""

_FOLDER_FRONTMATTER: Final[str] = """---
title: Product Guides
content_type: folder
folder_id: "7654321"
---
"""

_FOLDER_COMMENT: Final[str] = """---
title: Product Guides
content_type: folder
---
<!-- confluence-folder-id: FOLDER_7654321 -->
"""

_COMMENT_FRONTMATTER: Final[str] = """<!--
title: 🏠 árvíztűrő tükörfúrógép
-->

Text
"""

_MERMAID_FRONTMATTER: Final[str] = """---
title: Tiny flow diagram
config:
  scale: 1
---
flowchart LR
    A[Component A] --> B[Component B]
    B --> C[Component C]
"""

_MERMAID_NO_FRONTMATTER: Final[str] = """flowchart LR
    A[Component A] --> B[Component B]
    B --> C[Component C]
"""

_MERMAID_MALFORMED_FRONTMATTER: Final[str] = """---
title: Tiny flow diagram
config:
  scale: 1.2.5
---
flowchart LR
    A[Component A] --> B[Component B]
    B --> C[Component C]
"""


class TestScanner(TypedTestCase):
    test_dir: Path

    @override
    def setUp(self) -> None:
        self.maxDiff = 1024
        self.test_dir = Path(__file__).parent / "scanner"

    def test_tag(self) -> None:
        document = Scanner().parse(_ID_ONLY)
        props = document.properties
        self.assertEqual(props.page_id, "1234")
        self.assertIsNone(props.space_key)
        self.assertIsNone(props.title)

    def test_json_frontmatter(self) -> None:
        document = Scanner().parse(_ID_SPACE_TITLE)
        props = document.properties
        self.assertEqual(props.page_id, "1234567")
        self.assertEqual(props.space_key, "~hunyadi")
        self.assertEqual(props.title, "🏠 árvíztűrő tükörfúrógép")

    def test_blank_document_frontmatter(self) -> None:
        document = Scanner().parse(_BLANK_DOCUMENT_FRONTMATTER)
        props = document.properties
        self.assertEqual(props.title, "Blank document")

    def test_folder_frontmatter(self) -> None:
        document = Scanner().parse(_FOLDER_FRONTMATTER)
        props = document.properties
        self.assertEqual(props.title, "Product Guides")
        self.assertEqual(props.content_type, "folder")
        self.assertEqual(props.folder_id, "7654321")
        self.assertFalse(document.text.strip())

    def test_folder_comment(self) -> None:
        document = Scanner().parse(_FOLDER_COMMENT)
        props = document.properties
        self.assertEqual(props.folder_id, "FOLDER_7654321")
        self.assertFalse(document.text.strip())

    def test_comment_frontmatter(self) -> None:
        document = Scanner().parse(_COMMENT_FRONTMATTER)
        props = document.properties
        self.assertEqual(props.title, "🏠 árvíztűrő tükörfúrógép")

    def test_yaml_frontmatter(self) -> None:
        document = Scanner().read(self.test_dir / "frontmatter.md")
        props = document.properties
        self.assertEqual(props.page_id, "19840101")
        self.assertIsNone(props.space_key)
        self.assertEqual(props.generated_by, "This page has been generated with md2conf.")
        self.assertEqual(props.title, "Markdown example document")
        self.assertEqual(props.tags, ["markdown", "confluence", "md", "wiki"])

    def test_byte_order_mark(self) -> None:
        document = Scanner().parse("\ufeff" + _ID_SPACE_TITLE)
        self.assertEqual(document, Scanner().parse(_ID_SPACE_TITLE))

        document = Scanner().parse("\ufeff" + _ID_ONLY)
        self.assertTrue(document.text.startswith("# Title\n"))

    def test_mermaid_frontmatter(self) -> None:
        properties = MermaidScanner().read(_MERMAID_FRONTMATTER)
        if properties.config is None:
            self.fail()
        self.assertEqual(properties.config.scale, 1)

    def test_mermaid_no_frontmatter(self) -> None:
        properties = MermaidScanner().read(_MERMAID_NO_FRONTMATTER)
        self.assertIsNone(properties.config)

    def test_mermaid_malformed_frontmatter(self) -> None:
        with self.assertRaises(BaseValidationError):
            MermaidScanner().read(_MERMAID_MALFORMED_FRONTMATTER)


if __name__ == "__main__":
    unittest.main()
