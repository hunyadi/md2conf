"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import importlib.resources as resources
import re
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Final

import lxml.etree as ET
from lxml.builder import ElementMaker

ElementType = ET._Element  # pyright: ignore [reportPrivateUsage]

# XML namespaces typically associated with Confluence Storage Format documents
_NAMESPACES: Final[Mapping[str, str]] = {
    "ac": "http://atlassian.com/content",
    "ri": "http://atlassian.com/resource/identifier",
}
for key, value in _NAMESPACES.items():
    ET.register_namespace(key, value)

HTML = ElementMaker()
AC_ELEM = ElementMaker(namespace=_NAMESPACES["ac"])
RI_ELEM = ElementMaker(namespace=_NAMESPACES["ri"])


class ParseError(RuntimeError):
    pass


def _qname(namespace_uri: str, name: str) -> str:
    return ET.QName(namespace_uri, name).text


def AC_ATTR(name: str) -> str:
    return _qname(_NAMESPACES["ac"], name)


def RI_ATTR(name: str) -> str:
    return _qname(_NAMESPACES["ri"], name)


@contextmanager
def entities() -> Generator[Path, None, None]:
    "Invokes a callable in the context of an entity definition file."

    if __package__ is not None:  # always true at run time
        resource_path = resources.files(__package__).joinpath("entities.dtd")
        with resources.as_file(resource_path) as dtd_path:
            yield dtd_path


_LINE_NUM_REGEXP = re.compile(r'<line-number value="(\d+)"\s?/>')
_POSITION_REGEXP = re.compile(r",? line \d+(, column \d+)?")


# inline elements that are separated by whitespace in rendered text
_INLINE_ELEMENTS: Final[Sequence[str]] = [
    "a",
    "abbr",
    "b",
    "cite",
    "code",
    "del",
    "em",
    "i",
    "img",
    "ins",
    "kbd",
    "line-number",
    "mark",
    "q",
    "s",
    "samp",
    "small",
    "span",
    "strong",
    "sub",
    "sup",
    "time",
    "u",
    "var",
    "x-emoji",
    AC_ATTR("emoticon"),
    AC_ATTR("image"),
    AC_ATTR("inline-comment-marker"),
    AC_ATTR("link"),
]


def _is_blank(text: str | None) -> bool:
    "True if there is no text other than XML whitespace, which does not include non-breaking space."

    return not text or not text.strip(" \t\r\n")


def _is_inline(elem: ElementType | None) -> bool:
    return elem is not None and elem.tag in _INLINE_ELEMENTS


def _remove_blank_text(root: ElementType) -> None:
    """
    Removes whitespace that only serves to lay out XML elements.

    Whitespace between two elements is kept if both are inline, e.g. `<b>one</b> <i>two</i>`, or if their parent also has text.
    """

    for elem in root.iter(ET.Element):
        if len(elem) < 1 or not _is_blank(elem.text):
            continue

        elem.text = None
        if not all(_is_blank(child.tail) for child in elem):
            continue

        for child in elem:
            if elem is root or not (_is_inline(child) and _is_inline(child.getnext())):
                child.tail = None


def _elements_from_strings(dtd_path: Path, items: list[str]) -> ElementType:
    """
    Creates an XML document tree from XML fragment strings.

    This function
    * adds an XML declaration,
    * wraps the content in a root element,
    * adds namespace declarations associated with Confluence documents.

    :param dtd_path: Path to a DTD document that defines entities like `&cent;` or `&copy;`.
    :param items: Strings to parse into XML fragments.
    :returns: An XML document as an element tree.
    """

    parser = ET.XMLParser(
        remove_blank_text=False,  # would also remove the space between inline elements
        remove_comments=True,
        strip_cdata=False,
        load_dtd=True,
    )

    ns_attr_list = "".join(f' xmlns:{key}="{value}"' for key, value in _NAMESPACES.items())

    data = [
        '<?xml version="1.0"?>',
        f'<!DOCTYPE ac:confluence PUBLIC "-//Atlassian//Confluence 4 Page//EN" "{dtd_path.as_posix()}"><root{ns_attr_list}>',
    ]
    data.extend(items)
    data.append("</root>")

    try:
        root = ET.fromstringlist(data, parser=parser)
    except ET.XMLSyntaxError as ex:
        # extract informative error message from exception object
        message = _POSITION_REGEXP.sub("", ex.msg)  # line and column do not map to Markdown source

        # identify error location in XML string (which does not map to Markdown source)
        line = ex.lineno
        column = ex.offset
        if line is None or column is None:
            raise ParseError(f"XML parse error: {message}") from None

        # get absolute position (zero-based offset) of XML parse error
        xml_text = "".join(data)
        xml_lines = xml_text.splitlines(True)
        abs_pos = sum(len(xml_line) for xml_line in xml_lines[: line - 1]) + (column - 1)

        # use embedded line number tags if available
        m: re.Match[str] | None
        start_line: int | None = None
        for m in _LINE_NUM_REGEXP.finditer(xml_text):
            if m.start() >= abs_pos:
                break
            start_line = int(m.group(1), base=10)
        end_line: int | None = None
        if m := _LINE_NUM_REGEXP.search(xml_text, pos=abs_pos):
            end_line = int(m.group(1), base=10)

        # (re-)raise custom exception object
        if start_line is not None or end_line is not None:
            start_line = start_line or 1
            end_line = end_line or len(xml_lines)
            raise ParseError(f"XML parse error in Markdown file between lines {start_line} and {end_line}: {message}") from None
        else:
            raise ParseError(f"XML parse error: {message}") from None

    _remove_blank_text(root)
    return root


def elements_from_strings(items: list[str]) -> ElementType:
    """
    Creates a Confluence Storage Format XML document tree from XML fragment strings.

    A root element is created to hold several XML fragments.

    :param items: Strings to parse into XML fragments.
    :returns: An XML document as an element tree.
    """

    with entities() as dtd_path:
        return _elements_from_strings(dtd_path, items)


def elements_from_string(content: str) -> ElementType:
    """
    Creates a Confluence Storage Format XML document tree from an XML string.

    :param content: String to parse into XML.
    :returns: An XML document as an element tree.
    """

    return elements_from_strings([content])


def _content_to_string(dtd_path: Path, content: str) -> str:
    tree = _elements_from_strings(dtd_path, [content])
    return ET.tostring(tree, pretty_print=True).decode()


def content_to_string(content: str) -> str:
    """
    Converts a Confluence Storage Format document returned by the Confluence REST API into a readable XML document.

    This function
    * adds an XML declaration,
    * wraps the content in a root element,
    * adds namespace declarations associated with Confluence documents.

    :param content: Confluence Storage Format content as a string.
    :returns: XML as a string.
    """

    with entities() as dtd_path:
        return _content_to_string(dtd_path, content)


_ROOT_REGEXP = re.compile(r"^<root\s+[^>]*>(.*)</root>\s*$", re.DOTALL)


def elements_to_string(root: ElementType) -> str:
    """
    Converts a Confluence Storage Format element tree into an XML string to push to Confluence REST API.

    :param root: Synthesized XML element tree of a Confluence Storage Format document.
    :returns: XML as a string.
    """

    xml = ET.tostring(root, encoding="utf8", method="xml").decode("utf8")
    if m := _ROOT_REGEXP.match(xml):
        return m.group(1)
    else:
        raise ValueError("expected: Confluence content")


def is_block_like(elem: ElementType) -> bool:
    return elem.tag in ["div", "li", "ol", "p", "pre", "td", "th", "ul"]


def normalize_inline(elem: ElementType) -> None:
    """
    Ensures that inline elements are direct children of an eligible block element.

    The following transformations are applied:

    * consecutive inline elements and text nodes that are the direct children of the parent element are wrapped into a `<p>`,
    * block elements are left intact,
    * leading and trailing whitespace in each block element is removed.

    The above steps transform an element tree such as
    ```
    <li>  to <em>be</em>, <ol/> not to <em>be</em>  </li>
    ```

    into another element tree such as
    ```
    <li><p>to <em>be</em>,</p><ol/><p>not to <em>be</em></p></li>
    ```
    """

    if not is_block_like(elem):
        raise ValueError(f"expected: block element; got: {elem.tag!s}")

    contents: list[ElementType] = []

    paragraph = HTML.p()
    contents.append(paragraph)
    if elem.text:
        paragraph.text = elem.text
        elem.text = None

    for child in elem:
        if is_block_like(child):
            contents.append(child)
            paragraph = HTML.p()
            contents.append(paragraph)
            if child.tail:
                paragraph.text = child.tail
                child.tail = None
        else:
            paragraph.append(child)

    for item in contents:
        # remove lead whitespace in the block element
        if item.text:
            item.text = item.text.lstrip()
        if len(item) > 0:
            # remove tail whitespace in the last child of the block element
            last = item[-1]
            if last.tail:
                last.tail = last.tail.rstrip()
        else:
            # remove tail whitespace directly in the block element content
            if item.text:
                item.text = item.text.rstrip()

        # ignore empty elements
        if item.tag != "p" or len(item) > 0 or item.text:
            elem.append(item)


# elements in which whitespace is normalized
_NORMALIZED_ELEMENTS: Final[Sequence[str]] = [
    "a",
    "b",
    "blockquote",
    "code",
    "del",
    "details",
    "div",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "i",
    "li",
    "p",
    "span",
    "strong",
    "sub",
    "summary",
    "sup",
    "td",
    "th",
    "u",
    "{" + _NAMESPACES["ac"] + "}link-body",
    "{" + _NAMESPACES["ac"] + "}rich-text-body",
    "{" + _NAMESPACES["ac"] + "}task-body",
]

# elements that are recursed into for whitespace normalization
_PASSTHROUGH_ELEMENTS: Final[Sequence[str]] = [
    *_NORMALIZED_ELEMENTS,
    "ol",
    "table",
    "tbody",
    "tfoot",
    "thead",
    "tr",
    "ul",
    "{" + _NAMESPACES["ac"] + "}link",
    "{" + _NAMESPACES["ac"] + "}structured-macro",
    "{" + _NAMESPACES["ac"] + "}task",
    "{" + _NAMESPACES["ac"] + "}task-list",
]


def normalize_whitespace(elem: ElementType) -> None:
    "Replaces linefeed with space in contexts where whitespace normalization is permitted."

    if not elem.text and len(elem) < 1:
        # empty element
        return

    if elem.tag not in _PASSTHROUGH_ELEMENTS:
        # element whose descendants are to be skipped
        return

    if elem.tag in _NORMALIZED_ELEMENTS:
        if elem.text:
            elem.text = elem.text.replace("\n", " ")
        for child in elem:
            if child.tail:
                child.tail = child.tail.replace("\n", " ")
    for child in elem:
        normalize_whitespace(child)


def canonicalize(content: str) -> str:
    "Converts a Confluence Storage Format (CSF) document to the normalized format."

    root = elements_from_string(content)
    for child in root:
        normalize_whitespace(child)
    return elements_to_string(root)
