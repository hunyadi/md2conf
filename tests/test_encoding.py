"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import codecs
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from md2conf.encoding import TextEncoding, read_file, read_text_encoding, write_file_encoding, write_text_encoding

# spellchecker: disable
_SAMPLE_TEXT = """
## Encoding

Characters outside of the ASCII range are also supported: e.g. árvíztűrő tükörfúrógép.

* Cyrillic: Кириллица
* Greek: Ελληνικά
* Hebrew: עברית
* Japanese: 日本語
* Korean: 한글
* Hiragana: ひらがな
* Katakana: カタカナ
* Kanji: 漢字
"""
# spellchecker: enable


class TestEncoding(unittest.TestCase):
    def test_read_write_encoding(self) -> None:
        encodings: list[tuple[TextEncoding, str, bytes]] = [
            ("utf-8", "utf-8", b""),
            ("utf-8-sig", "utf-8", codecs.BOM_UTF8),
            ("utf-16-le", "utf-16-le", codecs.BOM_UTF16_LE),
            ("utf-16-be", "utf-16-be", codecs.BOM_UTF16_BE),
        ]
        with TemporaryDirectory() as directory:
            source = Path(directory) / "source.txt"
            target = Path(directory) / "target.txt"
            for encoding, codec, bom in encodings:
                with self.subTest(encoding=encoding):
                    original = bom + _SAMPLE_TEXT.replace("\n", os.linesep).encode(codec)
                    source.write_bytes(original)

                    content, detected = read_text_encoding(source)
                    self.assertEqual(content, _SAMPLE_TEXT)
                    self.assertEqual(detected, encoding)

                    with read_file(source) as stream:
                        self.assertEqual(stream.readline(), "\n")
                        self.assertEqual(stream.read(), _SAMPLE_TEXT[1:])
                    self.assertTrue(stream.closed)

                    write_text_encoding(target, content, detected)
                    self.assertEqual(target.read_bytes(), original)
                    self.assertEqual(read_text_encoding(target), (_SAMPLE_TEXT, encoding))

                    with write_file_encoding(target, encoding) as stream:
                        stream.write(content[:1])
                        stream.write(content[1:])
                    self.assertTrue(stream.closed)
                    self.assertEqual(target.read_bytes(), original)

                    with write_file_encoding(target, encoding):
                        pass
                    self.assertEqual(target.read_bytes(), bom)

    def test_invalid_encoding(self) -> None:
        cases: list[tuple[bytes, type[BaseException]]] = [
            (codecs.BOM_UTF32_LE + "text".encode("utf-32-le"), UnicodeError),
            (codecs.BOM_UTF32_BE + "text".encode("utf-32-be"), UnicodeError),
            (b"\xff", UnicodeDecodeError),
            (codecs.BOM_UTF16_LE + b"\x00", UnicodeDecodeError),
            (codecs.BOM_UTF16_BE + b"\x00", UnicodeDecodeError),
        ]
        with TemporaryDirectory() as directory:
            source = Path(directory) / "source.txt"
            for data, error in cases:
                with self.subTest(data=data):
                    source.write_bytes(data)
                    with self.assertRaises(error):
                        read_text_encoding(source)
                    with self.assertRaises(error):
                        with read_file(source) as stream:
                            stream.read()
                    self.assertEqual(source.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
