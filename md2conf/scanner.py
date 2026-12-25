"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeVar

from .coalesce import coalesce_dataclass
from .frontmatter import extract_frontmatter_json, extract_value
from .options_converter import LayoutOptions
from .serializer import JsonType, json_to_object

T = TypeVar("T")


@dataclass
class AliasProperties:
    """
    An object that holds properties extracted from the front-matter of a Markdown document.

    :param confluence_page_id: Confluence page ID. (Alternative name for JSON de-serialization.)
    :param confluence_space_key: Confluence space key. (Alternative name for JSON de-serialization.)
    """

    confluence_page_id: str | None = None
    confluence_space_key: str | None = None


@dataclass
class DocumentProperties:
    """
    An object that holds properties extracted from the front-matter of a Markdown document.

    :param page_id: Confluence page ID.
    :param folder_id: Confluence folder ID.
    :param content_type: Confluence content type represented by this document.
    :param space_key: Confluence space key.
    :param generated_by: Text identifying the tool that generated the document.
    :param title: The title extracted from front-matter.
    :param tags: A list of tags (content labels) extracted from front-matter.
    :param synchronized: True if the document content is parsed and synchronized with Confluence.
    :param properties: A dictionary of key-value pairs extracted from front-matter to apply as page properties.
    :param layout: Layout options for content on a Confluence page.
    """

    page_id: str | None = None
    folder_id: str | None = None
    content_type: Literal["page", "folder"] | None = None
    space_key: str | None = None
    generated_by: str | None = None
    title: str | None = None
    tags: list[str] | None = None
    synchronized: bool | None = None
    properties: dict[str, JsonType] | None = None
    layout: LayoutOptions | None = None


@dataclass
class ScannedDocument:
    """
    An object that holds properties extracted from a Markdown document, including remaining source text.

    :param properties: Properties extracted from the front-matter of a Markdown document.
    :param text: Text that remains after front-matter and inline properties have been extracted.
    :param start_line_number: The first line of the Markdown document excluding front-matter, or 1 if there is no front-matter.
    """

    properties: DocumentProperties
    text: str
    start_line_number: int


_PAGE_ID_REGEXP = re.compile(r"<!--\s+confluence[-_]page[-_]id:\s*(\d+)\s+-->")
_FOLDER_ID_REGEXP = re.compile(r"<!--\s+confluence[-_]folder[-_]id:\s*(\S+)\s+-->")
_SPACE_KEY_REGEXP = re.compile(r"<!--\s+confluence[-_]space[-_]key:\s*(\S+)\s+-->")
_GENERATED_BY_REGEXP = re.compile(r"<!--\s+generated[-_]by:\s*(.*)\s+-->")


class Scanner:
    def read(self, absolute_path: Path) -> ScannedDocument:
        """
        Extracts essential properties from a Markdown document.
        """

        text = absolute_path.read_text(encoding="utf-8")
        return self.parse(text)

    def parse(self, text: str) -> ScannedDocument:
        """
        Extracts essential properties from a Markdown document.
        """

        # a byte order mark would hide front-matter or a heading at the beginning of the document
        text = text.removeprefix("\ufeff")

        # extract Confluence page ID
        page_id, text = extract_value(_PAGE_ID_REGEXP, text)

        # extract Confluence folder ID
        folder_id, text = extract_value(_FOLDER_ID_REGEXP, text)

        # extract Confluence space key
        space_key, text = extract_value(_SPACE_KEY_REGEXP, text)

        # extract 'generated-by' tag text
        generated_by, text = extract_value(_GENERATED_BY_REGEXP, text)

        body_props = DocumentProperties(page_id=page_id, folder_id=folder_id, space_key=space_key, generated_by=generated_by)

        # extract front-matter
        frontmatter, text = extract_frontmatter_json(text)
        if frontmatter is not None:
            frontmatter_props = json_to_object(DocumentProperties, frontmatter.data)
            alias_props = json_to_object(AliasProperties, frontmatter.data)
            if alias_props.confluence_page_id is not None:
                frontmatter_props.page_id = alias_props.confluence_page_id
            if alias_props.confluence_space_key is not None:
                frontmatter_props.space_key = alias_props.confluence_space_key
            props = coalesce_dataclass(body_props, frontmatter_props)
            start_line_number = frontmatter.outer_line_count + 1
        else:
            props = body_props
            start_line_number = 1

        return ScannedDocument(properties=props, text=text, start_line_number=start_line_number)
