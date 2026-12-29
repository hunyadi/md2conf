"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import codecs
import io
from contextlib import ExitStack
from pathlib import Path
from typing import Literal

from .compatibility import assert_never

TextEncoding = Literal["utf-8", "utf-8-sig", "utf-16-le", "utf-16-be"]
TextCodec = Literal["utf-8", "utf-16-le", "utf-16-be"]


def read_file_encoding(path: Path) -> tuple[io.TextIOWrapper, TextEncoding]:
    """Opens a text file for reading, detecting UTF-8 and BOM-marked UTF-16."""

    with ExitStack() as stack:
        stream = stack.enter_context(path.open("rb"))
        prefix = stream.read(4)
        encoding: TextEncoding
        codec: TextCodec
        if prefix.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
            raise UnicodeError(f"UTF-32 is not supported for reading file: {path}")
        elif prefix.startswith(codecs.BOM_UTF16_LE):
            encoding = "utf-16-le"
            codec = "utf-16-le"
            offset = len(codecs.BOM_UTF16_LE)
        elif prefix.startswith(codecs.BOM_UTF16_BE):
            encoding = "utf-16-be"
            codec = "utf-16-be"
            offset = len(codecs.BOM_UTF16_BE)
        elif prefix.startswith(codecs.BOM_UTF8):
            encoding = "utf-8-sig"
            codec = "utf-8"
            offset = len(codecs.BOM_UTF8)
        else:
            encoding = "utf-8"
            codec = "utf-8"
            offset = 0

        stream.seek(offset)
        text_stream = io.TextIOWrapper(stream, encoding=codec)
        stack.pop_all()
        return text_stream, encoding


def read_file(path: Path) -> io.TextIOWrapper:
    """Opens a text file for reading, detecting UTF-8 and BOM-marked UTF-16."""

    stream, _ = read_file_encoding(path)
    return stream


def read_text_encoding(path: Path) -> tuple[str, TextEncoding]:
    """Reads text from a file, detecting UTF-8 and BOM-marked UTF-16."""

    stream, encoding = read_file_encoding(path)
    with stream:
        return stream.read(), encoding


def read_text(path: Path) -> str:
    """Reads text from a file, detecting UTF-8 and BOM-marked UTF-16."""

    text, _ = read_text_encoding(path)
    return text


def _encoding_bom_codec(encoding: TextEncoding) -> tuple[bytes, TextCodec]:
    match encoding:
        case "utf-8":
            return b"", "utf-8"
        case "utf-8-sig":
            return codecs.BOM_UTF8, "utf-8"
        case "utf-16-le":
            return codecs.BOM_UTF16_LE, "utf-16-le"
        case "utf-16-be":
            return codecs.BOM_UTF16_BE, "utf-16-be"
        case _:
            assert_never(encoding)


def write_file_encoding(path: Path, encoding: TextEncoding) -> io.TextIOWrapper:
    """Opens a text file for writing using the specified encoding and byte order mark."""

    bom, codec = _encoding_bom_codec(encoding)
    with ExitStack() as stack:
        stream = stack.enter_context(path.open("wb"))
        stream.write(bom)
        text_stream = io.TextIOWrapper(stream, encoding=codec)
        stack.pop_all()
        return text_stream


def write_text_encoding(path: Path, text: str, encoding: TextEncoding) -> None:
    """Writes text to a file using the specified encoding and byte order mark."""

    with write_file_encoding(path, encoding) as stream:
        stream.write(text)


def write_text(path: Path, text: str) -> None:
    """Writes UTF-8 text to a file without a byte order mark."""

    write_text_encoding(path, text, "utf-8")
