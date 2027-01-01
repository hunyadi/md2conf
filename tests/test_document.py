"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import os
import shutil
import unittest
from pathlib import Path

from md2conf.collection import ConfluencePageCollection, ConfluenceUserCollection
from md2conf.compatibility import override
from md2conf.converter import ConfluenceDocument, ConfluenceDocumentFactory
from md2conf.markdown import PythonMarkdownHTMLConverter
from md2conf.metadata import ConfluencePageMetadata, ConfluenceSiteMetadata
from md2conf.options import ProcessorOptions
from md2conf.options_converter import ConverterOptions
from tests.utility import TypedTestCase


class TestDocument(TypedTestCase):
    out_dir: Path
    sample_dir: Path
    document_factory: ConfluenceDocumentFactory

    @override
    def setUp(self) -> None:
        test_dir = Path(__file__).parent.resolve(True)
        parent_dir = test_dir.parent

        self.out_dir = test_dir / "output"
        self.sample_dir = parent_dir / "sample"
        os.makedirs(self.out_dir, exist_ok=True)
        self.document_factory = ConfluenceDocumentFactory(PythonMarkdownHTMLConverter())

    def create_document(self, document_path: Path, options: ProcessorOptions, page_metadata: ConfluencePageCollection) -> ConfluenceDocument:
        _, document = self.document_factory.create(
            document_path,
            options,
            self.sample_dir,
            ConfluenceSiteMetadata(domain="example.com", base_path="/wiki/", space_key="SPACE_KEY"),
            page_metadata,
            ConfluenceUserCollection(),
        )
        return document

    @override
    def tearDown(self) -> None:
        shutil.rmtree(self.out_dir)

    def test_markdown(self) -> None:
        document_path = self.sample_dir / "index.md"
        metadata = ConfluencePageCollection()
        metadata.add(
            document_path,
            ConfluencePageMetadata(
                page_id="PAGE_ID",
                space_key="SPACE_KEY",
                title="Publish Markdown to Confluence",
                synchronized=False,
            ),
        )
        document = self.create_document(
            document_path,
            ProcessorOptions(
                converter=ConverterOptions(
                    render_drawio=False,
                    render_mermaid=False,
                    render_plantuml=False,
                    render_latex=False,
                )
            ),
            metadata,
        )
        self.assertListEqual(document.links, [])
        self.assertListEqual(document.images, [])
        (self.out_dir / "document.html").write_text(document.xhtml(), encoding="utf-8")

    def test_markdown_attachments(self) -> None:
        document_path = self.sample_dir / "attachments.md"
        metadata = ConfluencePageCollection()
        metadata.add(
            document_path,
            ConfluencePageMetadata(
                page_id="PAGE_ID",
                space_key="SPACE_KEY",
                title="Images and documents",
                synchronized=False,
            ),
        )
        document = self.create_document(
            document_path,
            ProcessorOptions(
                converter=ConverterOptions(
                    render_drawio=False,
                    render_mermaid=False,
                    render_plantuml=False,
                    render_latex=False,
                )
            ),
            metadata,
        )
        self.assertListEqual(document.links, [])
        self.assertListEqual(
            [item.path for item in document.images],
            [
                self.sample_dir / "figure" / "blue.jpg",
                self.sample_dir / "figure" / "interoperability.png",
                self.sample_dir / "figure" / "interoperability.png",  # preferred over `interoperability.svg`
                self.sample_dir / "figure" / "diagram.drawio",
                self.sample_dir / "figure" / "mermaid.mmd",
                self.sample_dir / "figure" / "plantuml.puml",
                self.sample_dir / "figure" / "arrow-down-left.svg",
                self.sample_dir / "figure" / "arrow-down-right.svg",
                self.sample_dir / "docs" / "sample.pdf",
                self.sample_dir / "docs" / "sample.docx",
                self.sample_dir / "docs" / "sample.xlsx",
                self.sample_dir / "docs" / "sample.odt",
                self.sample_dir / "docs" / "sample.ods",
            ],
        )
        (self.out_dir / "document.html").write_text(document.xhtml(), encoding="utf-8")

    def test_percent_encoded_urls(self) -> None:
        document_path = self.out_dir / "index.md"
        document_path.write_text(
            "[page](my%20page.md)\n\n[heading](#%C3%A9t%C3%A9)\n\n[file](my%20file.pdf)\n\n![image](my%20image.png)\n\n[user](mailto:first%2Blast@example.com)\n",
            encoding="utf-8",
        )
        (self.out_dir / "my file.pdf").touch()
        shutil.copy(self.sample_dir / "figure" / "interoperability.png", self.out_dir / "my image.png")

        metadata = ConfluencePageCollection()
        for path, page_id in ((document_path, "INDEX_ID"), (self.out_dir / "my page.md", "PAGE_ID")):
            metadata.add(path, ConfluencePageMetadata(page_id=page_id, space_key="SPACE_KEY", title="Title", synchronized=False))
        users = ConfluenceUserCollection()
        users.add("first+last@example.com", "ACCOUNT_ID")

        _, document = self.document_factory.create(
            document_path,
            ProcessorOptions(converter=ConverterOptions(heading_anchors=True, user_mentions=True)),
            self.out_dir,
            ConfluenceSiteMetadata(domain="example.com", base_path="/wiki/", space_key="SPACE_KEY"),
            metadata,
            users,
        )
        self.assertListEqual(document.links, ["my%20page.md"])
        self.assertListEqual([item.path for item in document.images], [self.out_dir / "my file.pdf", self.out_dir / "my image.png"])
        xhtml = document.xhtml()
        self.assertIn("/pages/PAGE_ID/", xhtml)
        self.assertIn('ac:anchor="été"', xhtml)
        self.assertIn('ri:account-id="ACCOUNT_ID"', xhtml)


if __name__ == "__main__":
    unittest.main()
