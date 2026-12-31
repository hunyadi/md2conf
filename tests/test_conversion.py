"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import hashlib
import logging
import os
import os.path
import re
import tempfile
import textwrap
import unittest
from pathlib import Path
from time import perf_counter

from md2conf.attachment import attachment_name
from md2conf.collection import ConfluencePageCollection, ConfluenceUserCollection
from md2conf.compatibility import override
from md2conf.converter import ConfluenceDocument, ConfluenceDocumentFactory
from md2conf.csf import canonicalize
from md2conf.encoding import read_text
from md2conf.latex import LATEX_ENABLED
from md2conf.markdown import PythonMarkdownHTMLConverter
from md2conf.matcher import Matcher, MatcherOptions
from md2conf.mermaid.render import has_mmdc
from md2conf.metadata import ConfluenceSiteMetadata
from md2conf.options import Markdown, ProcessorOptions
from md2conf.options_converter import ConverterOptions, ImageLayoutOptions, LayoutOptions
from md2conf.plantuml.render import compress_plantuml_data, has_plantuml, render_diagram
from md2conf.svg import get_svg_dimensions
from tests import emoji
from tests.mermaid_tree import MermaidTreeExtensionFactory
from tests.utility import TypedTestCase

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(funcName)s [%(lineno)d] - %(message)s",
)


def substitute(root_dir: Path, content: str) -> str:
    "Converts a Confluence Storage Format (CSF) expectation template into a concrete match."

    def _repl_embed(m: re.Match[str]) -> str:
        "Replaces an embedding placeholder with the concrete attachment file name computed using a hash algorithm."

        relative_path = m.group(1)
        absolute_path = root_dir / relative_path
        file_content = read_text(absolute_path).rstrip()
        hash = hashlib.md5(file_content.encode()).hexdigest()
        extension = absolute_path.suffix if absolute_path.suffix != ".puml" else ".svg"
        return attachment_name(f"embedded_{hash}{extension}")

    embed_pattern = re.compile(r"EMBED\(([^()]+)\)")
    content = embed_pattern.sub(_repl_embed, content)

    def _repl_data(m: re.Match[str]) -> str:
        "Replaces a DATA placeholder with compressed PlantUML source."

        relative_path = m.group(1)
        absolute_path = root_dir / relative_path
        file_content = read_text(absolute_path).rstrip()
        return compress_plantuml_data(file_content)

    data_pattern = re.compile(r"DATA\(([^()]+)\)")
    content = data_pattern.sub(_repl_data, content)

    dims_cache: dict[Path, tuple[int, int]] = {}

    def _repl_dimensions(m: re.Match[str]) -> str:
        "Replaces WIDTH/HEIGHT placeholders with actual SVG dimensions."

        relative_path = m.group(2)
        absolute_path = root_dir / relative_path

        dims = dims_cache.get(absolute_path)
        if dims is not None:
            width, height = dims
        else:
            file_content = read_text(absolute_path).rstrip()
            svg_data = render_diagram(file_content, "svg")
            dims = get_svg_dimensions(svg_data)
            if dims is not None:
                dims_cache[absolute_path] = dims
                width, height = dims
            else:
                width = 0
                height = 0

        dimension_type = m.group(1)  # "WIDTH" or "HEIGHT"
        match dimension_type:
            case "WIDTH":
                return str(width)
            case "HEIGHT":
                return str(height)
            case _:
                return dimension_type  # return placeholder

    if has_plantuml():
        dimension_pattern = re.compile(r"(WIDTH|HEIGHT)\(([^()]+)\)")
        content = dimension_pattern.sub(_repl_dimensions, content)
    else:
        plantuml_pattern = re.compile(r"<!-- if plantuml -->.*?<!-- endif plantuml -->", re.DOTALL)
        content = plantuml_pattern.sub("", content)

    return canonicalize(content)


def standardize(content: str) -> str:
    "Converts a Confluence Storage Format (CSF) document to the normalized format, removing unique identifiers."

    uuid_pattern = re.compile(r"(?<![0-9a-fA-F])([0-9a-fA-F-]{36})(?![0-9a-fA-F])")
    content = uuid_pattern.sub("UUID", content)

    return canonicalize(content)


class TestConversion(TypedTestCase):
    source_dir: Path
    target_dir: Path
    site_metadata: ConfluenceSiteMetadata
    document_factory: ConfluenceDocumentFactory

    @override
    def setUp(self) -> None:
        self.maxDiff = None

        test_dir = Path(__file__).parent
        self.source_dir = test_dir / "source"
        self.target_dir = test_dir / "target"
        self.site_metadata = ConfluenceSiteMetadata(domain="example.com", base_path="/wiki/", space_key="SPACE_KEY")
        self.page_metadata = ConfluencePageCollection()
        self.user_metadata = ConfluenceUserCollection()
        self.document_factory = ConfluenceDocumentFactory(PythonMarkdownHTMLConverter())

    def create_document(self, path: Path, options: ProcessorOptions) -> ConfluenceDocument:
        _, document = self.document_factory.create(
            path,
            options,
            self.source_dir,
            self.site_metadata,
            self.page_metadata,
            self.user_metadata,
        )
        return document

    def test_markdown(self) -> None:
        emoji.generate_source(self.source_dir / "emoji.md")
        emoji.generate_target(self.target_dir / "emoji.xml")

        matcher = Matcher(self.source_dir, options=MatcherOptions(source=".mdignore", extension="md"))

        entries: list[os.DirEntry[str]] = []
        for entry in os.scandir(self.source_dir):
            if entry.is_dir():
                continue

            if matcher.is_excluded(entry):
                continue

            entries.append(entry)

        entries.sort(key=lambda e: e.name)
        for entry in entries:
            name, _ = os.path.splitext(entry.name)

            with self.subTest(name=name):
                with open(self.target_dir / f"{name}.xml", "r", encoding="utf-8") as f:
                    expected = substitute(self.target_dir, f.read())

                converter_options = ConverterOptions(
                    prefer_raster=False,
                    render_drawio=True,
                    render_mermaid=False,
                    render_plantuml=False,
                    render_latex=False,
                )

                doc = self.create_document(
                    self.source_dir / f"{name}.md",
                    ProcessorOptions(converter=converter_options, line_numbers=False),
                )
                actual = standardize(doc.xhtml())
                self.assertEqual(actual, expected)

                doc = self.create_document(
                    self.source_dir / f"{name}.md",
                    ProcessorOptions(converter=converter_options, line_numbers=True),
                )
                actual = standardize(doc.xhtml())
                self.assertEqual(actual, expected)

    def test_encoding(self) -> None:
        with open(self.target_dir / "encoding" / "utf.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        encoding_dir = self.source_dir / "encoding"
        for entry in os.scandir(encoding_dir):
            if not entry.is_file() or not entry.name.endswith(".md"):
                continue

            name, _ = os.path.splitext(entry.name)
            with self.subTest(name=name):
                doc = self.create_document(
                    encoding_dir / entry.name,
                    ProcessorOptions(),
                )
                self.assertEqual(doc.title, "Encoding")
                actual = standardize(doc.xhtml())
                self.assertEqual(actual, expected)

    def test_admonitions(self) -> None:
        doc = self.create_document(
            self.source_dir / "admonition.md",
            ProcessorOptions(converter=ConverterOptions(use_panel=True)),
        )
        self.assertEqual(doc.title, "Admonitions")
        actual = standardize(doc.xhtml())

        with open(self.target_dir / "panel.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        self.assertEqual(actual, expected)

    def test_alert_content(self) -> None:
        "Blocks in alerts and admonitions are converted the same way as elsewhere on the page."

        def convert(text: str) -> str:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".md", dir=self.source_dir, delete=False) as file:
                path = Path(file.name)
                self.addCleanup(path.unlink)
                file.write(f"<!-- confluence-page-id: 00000000000 -->\n\n{text}\n")

            converter_options = ConverterOptions(heading_anchors=True, render_latex=False, render_mermaid=False)
            document = self.create_document(path, ProcessorOptions(generated_by=None, converter=converter_options))
            return standardize(document.xhtml())

        blocks = {
            "code": "```python\nfor name in names:\n    print(name)\n```",
            "diagram": "```mermaid\ngraph TD\n```",
            "math": "$$\nx^2\n$$",
            "heading": "### Heading",
            "ordered list": "1. first\n2. second",
            "task list": "- [ ] open\n- [x] done",
            "table": "| A | B |\n| - | - |\n| 1 | 2 |",
            "alert": "> [!WARNING]\n> Inner alert",
            "admonition": "!!! warning\n    Inner admonition",
        }
        containers = {
            "GitHub": ("> [!NOTE]\n> Outer alert", "> "),
            "GitLab": ("> NOTE: Outer alert", "> "),
            "admonition": ("!!! note\n    Outer admonition", "    "),
        }
        for block_name, block in blocks.items():
            expected = convert(block)
            for container_name, (start, prefix) in containers.items():
                with self.subTest(block=block_name, container=container_name):
                    content = textwrap.indent(f"\n\n{block}", prefix, lambda _: True)
                    actual = convert(start + content.removeprefix(prefix))
                    self.assertIn(f"</p>{expected}</ac:rich-text-body>", actual)

    def test_task_list_disabled(self) -> None:
        doc = self.create_document(
            self.source_dir / "tasklist.md",
            ProcessorOptions(converter=ConverterOptions(task_lists=False)),
        )
        actual = doc.xhtml()

        self.assertNotIn("<ac:task-list>", actual)
        self.assertIn("<ul>", actual)
        self.assertIn("[x]", actual)
        self.assertIn("[ ]", actual)

    def test_broken_links(self) -> None:
        with self.assertLogs(level=logging.WARNING) as cm:
            doc = self.create_document(
                self.source_dir / "missing.md",
                ProcessorOptions(converter=ConverterOptions(force_valid_url=False)),
            )
            self.assertEqual(doc.title, "Broken links")
            actual = standardize(doc.xhtml())

        # check if all broken links have been found (anchor `href` & image `src`)
        self.assertEqual(len(cm.records), 6)

        with open(self.target_dir / "missing.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        self.assertEqual(actual, expected)

    def test_extension(self) -> None:
        doc = self.create_document(
            self.source_dir / "extension.md",
            ProcessorOptions(
                converter=ConverterOptions(
                    # disable default extensions, register a custom hook for Mermaid
                    extensions=[MermaidTreeExtensionFactory()]
                )
            ),
        )
        actual = standardize(doc.xhtml())

        with open(self.target_dir / "extension.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        self.assertEqual(actual, expected)

    def test_heading_anchors(self) -> None:
        doc = self.create_document(
            self.source_dir / "anchors.md",
            ProcessorOptions(converter=ConverterOptions(heading_anchors=True)),
        )
        self.assertEqual(doc.title, "Anchors")
        actual = standardize(doc.xhtml())

        with open(self.target_dir / "anchors.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        self.assertEqual(actual, expected)

    def test_heading_slug(self) -> None:
        doc = self.create_document(
            self.source_dir / "slug.md",
            ProcessorOptions(converter=ConverterOptions(heading_anchors=True)),
        )
        actual = standardize(doc.xhtml())

        with open(self.target_dir / "slug.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        self.assertEqual(actual, expected)

    def test_images(self) -> None:
        doc = self.create_document(
            self.source_dir / "images" / "images.md",
            ProcessorOptions(),
        )
        actual = standardize(doc.xhtml())

        with open(self.target_dir / "images" / "images.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        self.assertEqual(actual, expected)

    def test_missing_title(self) -> None:
        doc = self.create_document(
            self.source_dir / "title.md",
            ProcessorOptions(),
        )
        self.assertIsNone(doc.title)

    def test_unique_title(self) -> None:
        doc = self.create_document(
            self.source_dir / "sections.md",
            ProcessorOptions(),
        )
        self.assertEqual(doc.title, "Sections")

    @unittest.skipUnless(has_mmdc(), "mmdc is not available")
    @unittest.skipUnless(os.getenv("TEST_MERMAID"), "mermaid tests are disabled")
    def test_mermaid_embedded_svg(self) -> None:
        document = self.create_document(
            self.source_dir / "mermaid.md",
            ProcessorOptions(
                converter=ConverterOptions(
                    render_mermaid=True,
                    diagram_output_format="svg",
                )
            ),
        )
        figure_dir = self.target_dir / "mermaid"
        self.assertEqual(len(document.embedded_files), sum(1 for _ in figure_dir.glob("*.mmd")))

    @unittest.skipUnless(has_mmdc(), "mmdc is not available")
    @unittest.skipUnless(os.getenv("TEST_MERMAID"), "mermaid tests are disabled")
    def test_mermaid_embedded_png(self) -> None:
        document = self.create_document(
            self.source_dir / "mermaid.md",
            ProcessorOptions(
                converter=ConverterOptions(
                    render_mermaid=True,
                    diagram_output_format="png",
                )
            ),
        )
        figure_dir = self.target_dir / "mermaid"
        self.assertEqual(len(document.embedded_files), sum(1 for _ in figure_dir.glob("*.mmd")))

    @unittest.skipUnless(has_plantuml(), "plantuml is not available")
    @unittest.skipUnless(os.getenv("TEST_PLANTUML"), "plantuml tests are disabled")
    def test_plantuml_embedded_svg(self) -> None:
        document = self.create_document(
            self.source_dir / "plantuml.md",
            ProcessorOptions(
                converter=ConverterOptions(
                    render_plantuml=True,
                    diagram_output_format="svg",
                )
            ),
        )
        figure_dir = self.target_dir / "plantuml"
        self.assertEqual(len(document.embedded_files), sum(1 for _ in figure_dir.glob("*.puml")))

    @unittest.skipUnless(has_plantuml(), "plantuml is not available")
    @unittest.skipUnless(os.getenv("TEST_PLANTUML"), "plantuml tests are disabled")
    def test_plantuml_embedded_png(self) -> None:
        document = self.create_document(
            self.source_dir / "plantuml.md",
            ProcessorOptions(
                converter=ConverterOptions(
                    render_plantuml=True,
                    diagram_output_format="png",
                )
            ),
        )
        figure_dir = self.target_dir / "plantuml"
        self.assertEqual(len(document.embedded_files), sum(1 for _ in figure_dir.glob("*.puml")))

    @unittest.skipUnless(LATEX_ENABLED, "matplotlib not installed")
    def test_latex_svg(self) -> None:
        document = self.create_document(
            self.source_dir / "math.md",
            ProcessorOptions(
                converter=ConverterOptions(
                    render_latex=True,
                    diagram_output_format="svg",
                )
            ),
        )
        self.assertEqual(len(document.embedded_files), 4)

    @unittest.skipUnless(LATEX_ENABLED, "matplotlib not installed")
    def test_latex_png(self) -> None:
        document = self.create_document(
            self.source_dir / "math.md",
            ProcessorOptions(
                converter=ConverterOptions(
                    render_latex=True,
                    diagram_output_format="png",
                )
            ),
        )
        self.assertEqual(len(document.embedded_files), 4)

    def test_max_image_width(self) -> None:
        "Test that max_image_width constrains display width while preserving original dimensions."
        doc = self.create_document(
            self.source_dir / "images.md",
            ProcessorOptions(
                converter=ConverterOptions(
                    prefer_raster=False,
                    layout=LayoutOptions(image=ImageLayoutOptions(max_width=100)),
                )
            ),
        )
        xhtml = doc.xhtml()

        # The vector.svg has natural dimensions of 200x200
        # With max_image_width=100, display width should be constrained to 100
        # but original-width should still be 200
        self.assertIn('ac:original-width="200"', xhtml)
        self.assertIn('ac:original-height="200"', xhtml)
        self.assertIn('ac:width="100"', xhtml)

    def test_max_image_width_no_constraint(self) -> None:
        "Test that images smaller than max_image_width are not constrained."
        doc = self.create_document(
            self.source_dir / "images.md",
            ProcessorOptions(
                converter=ConverterOptions(
                    prefer_raster=False,
                    layout=LayoutOptions(image=ImageLayoutOptions(max_width=500)),
                )
            ),
        )
        xhtml = doc.xhtml()

        # The vector.svg has natural dimensions of 200x200
        # With max_image_width=500, no constraint should be applied
        # so ac:width should equal the natural width
        self.assertIn('ac:original-width="200"', xhtml)
        self.assertIn('ac:width="200"', xhtml)

    def test_generated_by_templated(self) -> None:
        "Test that generated_by option supports templating."
        test_file_path = self.source_dir / "images" / "images.md"
        doc = self.create_document(
            test_file_path,
            ProcessorOptions(generated_by=Markdown("File: %{filename} | Path: %{filepath} | Stem: %{filestem} | Dirname: %{filedir}")),
        )
        xhtml = doc.xhtml()
        self.assertIn("File: images.md", xhtml)
        self.assertIn(f"Path: {test_file_path.relative_to(self.source_dir).as_posix()}", xhtml)
        self.assertIn("Stem: images", xhtml)
        self.assertIn("Dirname: images", xhtml)

    def test_skip_title_heading_enabled(self) -> None:
        """Test that the first heading is removed when skip_title_heading is enabled."""
        doc = self.create_document(
            self.source_dir / "skip_title_heading.md",
            ProcessorOptions(converter=ConverterOptions(skip_title_heading=True)),
        )
        self.assertEqual(doc.title, "Document Title")
        actual = standardize(doc.xhtml())

        with open(self.target_dir / "skip_title_heading_removed.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        self.assertEqual(actual, expected)

    def test_skip_title_heading_disabled(self) -> None:
        """Test that the first heading is preserved when skip_title_heading is disabled (default)."""
        doc = self.create_document(
            self.source_dir / "skip_title_heading.md",
            ProcessorOptions(converter=ConverterOptions(skip_title_heading=False)),
        )
        self.assertEqual(doc.title, "Document Title")
        actual = standardize(doc.xhtml())

        with open(self.target_dir / "skip_title_heading_preserved.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        self.assertEqual(actual, expected)

    def test_skip_title_heading_frontmatter(self) -> None:
        """Test that heading is preserved when title comes from front-matter, even with flag enabled."""
        doc = self.create_document(
            self.source_dir / "skip_title_heading_frontmatter.md",
            ProcessorOptions(converter=ConverterOptions(skip_title_heading=True)),
        )
        self.assertEqual(doc.title, "Title from Front-matter")
        actual = standardize(doc.xhtml())

        with open(self.target_dir / "skip_title_heading_frontmatter.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        self.assertEqual(actual, expected)

    def test_skip_title_heading_multiple(self) -> None:
        """Test that headings are preserved when there are multiple top-level headings."""
        doc = self.create_document(
            self.source_dir / "skip_title_heading_multiple.md",
            ProcessorOptions(converter=ConverterOptions(skip_title_heading=True)),
        )
        self.assertIsNone(doc.title)  # No unique title can be extracted
        actual = standardize(doc.xhtml())

        with open(self.target_dir / "skip_title_heading_multiple.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        self.assertEqual(actual, expected)

    def test_skip_title_heading_abstract(self) -> None:
        """Test that abstract text before heading flows into content when heading is removed."""
        doc = self.create_document(
            self.source_dir / "skip_title_heading_abstract.md",
            ProcessorOptions(converter=ConverterOptions(skip_title_heading=True)),
        )
        self.assertEqual(doc.title, "Document Title")
        actual = standardize(doc.xhtml())

        with open(self.target_dir / "skip_title_heading_abstract_removed.xml", "r", encoding="utf-8") as f:
            expected = substitute(self.target_dir, f.read())

        self.assertEqual(actual, expected)

    def test_unknown_code_language_passthrough(self) -> None:
        """With force_valid_language=False, unknown language names are passed through."""
        converter_options = ConverterOptions(
            force_valid_language=False,
        )
        doc = self.create_document(
            self.source_dir / "unknown_code_language.md",
            ProcessorOptions(converter=converter_options, line_numbers=False),
        )
        actual = standardize(doc.xhtml())

        self.assertIn('ac:name="language">zig<', actual)

    def test_many_paragraphs_processing_time(self) -> None:
        """Tests that converting a large document of simple paragraphs remains fast."""

        paragraph_count = 40000
        paragraphs = ["first", *("text" for _ in range(paragraph_count - 2)), "last"]
        text = "<!-- confluence-page-id: 00000000000 -->\n\n" + "\n\n".join(paragraphs) + "\n"

        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".md", dir=self.source_dir, delete=False) as file:
            path = Path(file.name)
            self.addCleanup(path.unlink)
            file.write(text)

        started = perf_counter()
        document = self.create_document(path, ProcessorOptions(generated_by=None))
        actual = document.xhtml()
        elapsed = perf_counter() - started

        expected = "".join(f"<p>{paragraph}</p>" for paragraph in paragraphs)
        self.assertEqual(actual, expected)
        self.assertLess(elapsed, 8.0, f"converting {paragraph_count} paragraphs took {elapsed:.2f} seconds")


if __name__ == "__main__":
    unittest.main()
