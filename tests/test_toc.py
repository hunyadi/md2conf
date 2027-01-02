"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import unittest
from typing import Final

from md2conf.toc import TableOfContentsBuilder, TableOfContentsEntry, headings, unique_title
from tests.utility import TypedTestCase

_MARKDOWN_CONTENT: Final[str] = """
# Section 1

#### Section 1.1
#### Section 1.2

`````md
# not a heading
```
not a heading
=============
`````

    ```
    # not a heading
        ```
    ```

Section 2
=========

Section 2.1
-----------

not a heading
-*-*-*-*-*-*-

## Section 2.2 ##
"""


class TestTableOfContents(TypedTestCase):
    "Simple unit tests without set-up or tear-down requirements."

    def test_hierarchy(self) -> None:
        builder = TableOfContentsBuilder()
        sections = [
            (2, "Section 1"),
            (3, "Section 1.1"),
            (3, "Section 1.2"),
            (6, "Section 1.2.1"),  # test skipping levels
            (6, "Section 1.2.2"),
            (3, "Section 1.3"),
            (4, "Section 1.3.1"),
            (2, "Section 2"),
        ]
        for level, text in sections:
            builder.add(level, text)
        expected = [
            TableOfContentsEntry(
                2,
                "Section 1",
                [
                    TableOfContentsEntry(3, "Section 1.1"),
                    TableOfContentsEntry(
                        3,
                        "Section 1.2",
                        [
                            TableOfContentsEntry(6, "Section 1.2.1"),
                            TableOfContentsEntry(6, "Section 1.2.2"),
                        ],
                    ),
                    TableOfContentsEntry(
                        3,
                        "Section 1.3",
                        [
                            TableOfContentsEntry(4, "Section 1.3.1"),
                        ],
                    ),
                ],
            ),
            TableOfContentsEntry(2, "Section 2"),
        ]
        self.assertEqual(expected, builder.tree)
        self.assertIsNone(builder.get_title())

    def test_title(self) -> None:
        builder = TableOfContentsBuilder()
        sections = [
            (2, "Title"),
            (3, "Section 1"),
            (3, "Section 2"),
            (4, "Section 2.1"),
        ]
        for level, text in sections:
            builder.add(level, text)
        expected = [
            TableOfContentsEntry(
                2,
                "Title",
                [
                    TableOfContentsEntry(3, "Section 1"),
                    TableOfContentsEntry(
                        3,
                        "Section 2",
                        [
                            TableOfContentsEntry(4, "Section 2.1"),
                        ],
                    ),
                ],
            ),
        ]
        self.assertEqual(expected, builder.tree)
        self.assertEqual(builder.get_title(), "Title")

        self.assertIsNone(unique_title(_MARKDOWN_CONTENT))

    def test_headings(self) -> None:
        builder = TableOfContentsBuilder()
        for heading in headings(_MARKDOWN_CONTENT.splitlines(keepends=True)):  # spellchecker: disable-line
            level, text = heading
            builder.add(level, text)

        expected = [
            TableOfContentsEntry(
                1,
                "Section 1",
                [
                    TableOfContentsEntry(4, "Section 1.1"),
                    TableOfContentsEntry(4, "Section 1.2"),
                ],
            ),
            TableOfContentsEntry(
                1,
                "Section 2",
                [
                    TableOfContentsEntry(2, "Section 2.1"),
                    TableOfContentsEntry(2, "Section 2.2"),
                ],
            ),
        ]
        self.assertEqual(expected, builder.tree)

    def test_inline_code_not_fence(self) -> None:
        """A line that starts with inline code must not hide the headings that follow."""

        content = "# First\n\n```code``` at the start of a paragraph\n\n# Second\n"
        self.assertEqual([(1, "First"), (1, "Second")], list(headings(content.splitlines(keepends=True))))  # spellchecker: disable-line
        self.assertIsNone(unique_title(content))

    def test_fence_with_language_does_not_close(self) -> None:
        """A marker followed by a language does not close a code block."""

        content = "# Title\n\n```\n```python\n# comment\n```\n\n## Section\n"
        self.assertEqual([(1, "Title"), (2, "Section")], list(headings(content.splitlines(keepends=True))))  # spellchecker: disable-line
        self.assertEqual(unique_title(content), "Title")

    def test_thematic_break_not_empty_heading(self) -> None:
        """A thematic break after a blank line must not become an empty setext heading."""

        cases = [
            (
                "## Only Section\n\ntext\n\n---\n\nmore\n",
                [(2, "Only Section")],
                "Only Section",
            ),
            (
                "# Title\n\nIntro\n\n---\n\n## Section\n",
                [(1, "Title"), (2, "Section")],
                "Title",
            ),
            (
                "\n---\n\n# Title\n",
                [(1, "Title")],
                "Title",
            ),
            (
                "Para text\n---\nMore\n",
                [(2, "Para text")],
                "Para text",
            ),
        ]
        for content, expected_headings, expected_title in cases:
            with self.subTest(content=content):
                self.assertEqual(list(headings(content.splitlines(keepends=True))), expected_headings)  # spellchecker: disable-line
                self.assertEqual(unique_title(content), expected_title)


if __name__ == "__main__":
    unittest.main()
