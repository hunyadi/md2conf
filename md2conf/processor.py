"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import hashlib
import logging
import os
import typing
from abc import abstractmethod
from collections.abc import Iterable
from pathlib import Path

import yaml

from .api_types import ConfluenceContentType, ConfluenceTypedID
from .collection import ConfluencePageCollection, ConfluenceUserCollection
from .compatibility import Self
from .converter import ConfluenceDocument, ConfluenceDocumentFactory, heading_id_text
from .encoding import read_file
from .environment import ArgumentError
from .markdown import PythonMarkdownHTMLConverter
from .matcher import DirectoryEntry, FileEntry, Matcher, MatcherOptions
from .metadata import ConfluenceSiteMetadata
from .options import ConfluencePageID, ProcessorOptions
from .scanner import Scanner
from .serializer import JsonType
from .text import user_references
from .toc import unique_title

LOGGER = logging.getLogger(__name__)


class ProcessorError(ValueError):
    "Raised in case there is an issue with Markdown sources, detected at an early validation stage."


class Node:
    "Base class for nodes in the document hierarchy."

    absolute_path: Path
    object_id: ConfluenceTypedID | None
    content_type: ConfluenceContentType
    title: str | None

    _children: list[Self]

    def __init__(self, absolute_path: Path, object_id: ConfluenceTypedID | None, content_type: ConfluenceContentType, title: str | None):
        self.absolute_path = absolute_path
        self.object_id = object_id
        self.content_type = content_type
        self.title = title
        self._children = []

    @property
    def is_folder(self) -> bool:
        return self.content_type is ConfluenceContentType.FOLDER

    def __len__(self) -> int:
        "Number of direct children of this node."

        return len(self._children)

    @property
    def name(self) -> str:
        return self.absolute_path.name

    def count(self) -> int:
        "Number of descendants in the sub-tree spanned by this node (excluding the top-level node)."

        c = len(self._children)
        for child in self._children:
            c += child.count()
        return c

    def first(self) -> Self:
        "Returns the first child node."

        if not self._children:
            raise IndexError("no children available")
        return self._children[0]

    def add_child(self, child: Self) -> None:
        "Adds a new node to the list of direct children."

        self._children.append(child)

    def children(self) -> Iterable[Self]:
        "Direct children of this node."

        yield from self._children

    def descendants(self) -> Iterable[Self]:
        """
        Descendants of this node, part of its sub-tree.

        Traversal follows depth-first search.
        """

        for child in self._children:
            yield child
            yield from child.descendants()

    def all(self) -> Iterable[Self]:
        """
        Descendants of this node, part of the sub-tree including the top-level node.

        Traversal follows depth-first search.
        """

        yield self
        for child in self._children:
            yield from child.all()


class DocumentNode(Node):
    "Represents a Markdown document in a hierarchy."

    space_key: str | None
    synchronized: bool
    users: set[tuple[str, str]]

    def __init__(
        self,
        absolute_path: Path,
        object_id: ConfluenceTypedID | None,
        content_type: ConfluenceContentType,
        space_key: str | None,
        title: str | None,
        synchronized: bool,
        users: set[tuple[str, str]],
    ):
        super().__init__(absolute_path, object_id, content_type, title)
        self.space_key = space_key
        self.synchronized = synchronized
        self.users = users


class Processor:
    """
    Processes a single Markdown page or a directory of Markdown pages.
    """

    options: ProcessorOptions
    site: ConfluenceSiteMetadata
    root_dir: Path
    global_properties: dict[str, JsonType]

    page_metadata: ConfluencePageCollection
    user_metadata: ConfluenceUserCollection

    _factory: ConfluenceDocumentFactory

    def __init__(
        self,
        options: ProcessorOptions,
        site: ConfluenceSiteMetadata,
        root_dir: Path,
    ) -> None:
        self.options = options
        self.site = site
        self.root_dir = root_dir

        self.global_properties = {}
        if self.options.global_properties is not None:
            with read_file(self.options.global_properties) as f:
                data = yaml.safe_load(f)
                if not isinstance(data, dict):
                    raise ValueError("expected: YAML/JSON dictionary of Confluence content properties")
                self.global_properties = typing.cast(dict[str, JsonType], data)

        self.page_metadata = ConfluencePageCollection()
        self.user_metadata = ConfluenceUserCollection()
        self._factory = ConfluenceDocumentFactory(PythonMarkdownHTMLConverter())

    def process_directory(self, local_dir: Path) -> None:
        """
        Recursively scans a directory hierarchy for Markdown files, and processes each, resolving cross-references.
        """

        local_dir = local_dir.resolve(True)
        LOGGER.info("Processing directory: %s", local_dir)

        # build index of all Markdown files in directory hierarchy
        root = DocumentNode(
            absolute_path=local_dir / "index.md",  # virtual node; not necessarily a real file
            object_id=None,
            content_type=ConfluenceContentType.PAGE,
            space_key=None,
            title=None,
            synchronized=False,
            users=set(),
        )
        self._index_directory(local_dir, root, Matcher(local_dir, options=MatcherOptions(source=".mdignore", extension="md")))
        LOGGER.info("Indexed %d document(s)", root.count())

        # verify that pages have unique titles and explicitly assigned page IDs
        self.check_documents(root)

        # synchronize directory tree structure with page hierarchy in space (find matching pages in Confluence)
        parent_to_children: dict[str, list[str]] = {}
        for child in root.children():
            parent_to_children.update(self._synchronize_structure(child))

        # synchronize Markdown files with Confluence pages
        self._synchronize_content(root, parent_to_children)

    def process_page(self, path: Path) -> None:
        """
        Processes a single Markdown file.
        """

        LOGGER.info("Processing page: %s", path)
        node = self._index_file(path)
        self.check_documents(node)
        self._synchronize_structure(node)
        self._synchronize_content(node, {})

    def check_documents(self, root: Node) -> None:
        "Verifies unique titles and explicit page IDs to avoid overwrites within the synchronized set."

        title_to_path: dict[str, Path] = {}
        duplicates_with_title: dict[str, set[Path]] = {}
        page_id_to_path: dict[str, Path] = {}
        duplicates_with_id: dict[str, set[Path]] = {}
        for node in root.all():
            if node.title is not None:
                path = title_to_path.get(node.title)
                if path is not None:
                    duplicates_with_title.setdefault(node.title, set()).update((path, node.absolute_path))
                else:
                    title_to_path[node.title] = node.absolute_path
            if node.object_id is not None:
                object_id = node.object_id.id  # page and folder IDs must be globally unique
                path = page_id_to_path.get(object_id)
                if path is not None:
                    duplicates_with_id.setdefault(object_id, set()).update((path, node.absolute_path))
                else:
                    page_id_to_path[object_id] = node.absolute_path
        if duplicates_with_title:
            duplicates = "; ".join(
                "title {!r}: {}".format(title, ", ".join(str(path) for path in sorted(paths))) for title, paths in sorted(duplicates_with_title.items())
            )
            raise ProcessorError(f"expected: each synchronized page to have a unique title but duplicates found in files: {duplicates}")
        if duplicates_with_id:
            duplicates = "; ".join(
                "page ID {!r}: {}".format(object_id, ", ".join(str(path) for path in sorted(paths))) for object_id, paths in sorted(duplicates_with_id.items())
            )
            raise ProcessorError(f"expected: each synchronized page to have a unique page ID but duplicates found in files: {duplicates}")

    def _synchronize_content(self, tree: DocumentNode, parent_to_children: dict[str, list[str]]) -> None:
        """
        Synchronizes content in Markdown files with Confluence pages in space, traversing the indexed directory hierarchy.
        """

        # fetch users referenced in any Markdown document part of the synchronization set
        users: set[tuple[str, str]] = set()
        for descendant in tree.all():
            users.update(descendant.users)

        if self.options.converter.user_mentions:
            self.user_metadata = self._synchronize_users(users)

        # ensure child pages have the same order as Markdown files in a parent directory
        self._synchronize_order(tree, parent_to_children)

        # synchronize page content with Markdown files
        for path, metadata in self.page_metadata.items():
            if metadata.synchronized:
                self._synchronize_page(path, ConfluencePageID(metadata.page_id))

    def _synchronize_page(self, path: Path, page_id: ConfluencePageID) -> None:
        """
        Synchronizes a single Markdown document with its corresponding Confluence page.
        """

        page_id, document = self._factory.create(path, self.options, self.root_dir, self.site, self.page_metadata, self.user_metadata)
        self._update_page(page_id, document, path)

    @abstractmethod
    def _synchronize_structure(self, tree: DocumentNode) -> dict[str, list[str]]:
        """
        Creates the cross-reference index and synchronizes the directory tree structure with the Confluence page hierarchy.

        Creates new Confluence pages as necessary, e.g. if no page is linked in the Markdown document, or no page is found with lookup by page title.

        May update the original Markdown document to add tags to associate the document with its corresponding Confluence page.

        :param tree: A hierarchy of documents to synchronize.
        :returns: A dictionary that maps parent page IDs to the list of their direct children in the order they appear.
        """
        ...

    @abstractmethod
    def _synchronize_order(self, tree: DocumentNode, parent_to_children: dict[str, list[str]]) -> None:
        """
        Recursively arranges child pages of a parent page in the same order as files in their parent directory.

        :param tree: A hierarchy of documents to synchronize.
        """
        ...

    @abstractmethod
    def _synchronize_users(self, users: set[tuple[str, str]]) -> ConfluenceUserCollection:
        """
        Fetches Confluence user account IDs.

        :param users: Set of tuples of email and (partial) display or public name for each user.
        :returns: Dictionary that maps email addresses to user account IDs.
        """
        ...

    @abstractmethod
    def _update_page(self, page_id: ConfluencePageID, document: ConfluenceDocument, path: Path) -> None:
        """
        Saves the document as Confluence Storage Format XHTML.
        """
        ...

    def _index_directory(self, local_dir: Path, parent: DocumentNode, matcher: Matcher) -> None:
        """
        Indexes Markdown files in a directory hierarchy recursively.
        """

        LOGGER.info("Indexing directory: %s", local_dir)

        files: list[FileEntry] = []
        directories: list[DirectoryEntry] = []
        for entry in os.scandir(local_dir):
            if matcher.is_excluded(entry):
                continue

            if entry.is_file():
                files.append(FileEntry(entry.name))
            elif entry.is_dir():
                directories.append(DirectoryEntry(entry.name))

        files.sort()
        directories.sort()

        # make page act as parent node
        parent_doc: Path | None = None
        if FileEntry("index.md") in files:
            parent_doc = local_dir / "index.md"
        elif FileEntry("README.md") in files:
            parent_doc = local_dir / "README.md"
        elif FileEntry(f"{local_dir.name}.md") in files:
            parent_doc = local_dir / f"{local_dir.name}.md"

        if parent_doc is None and self.options.keep_hierarchy:
            parent_doc = local_dir / "index.md"

            # create a blank page for directory entry
            parent_doc.write_text("[[_LISTING_]]\n", encoding="ascii")

        if parent_doc is not None:
            parent_entry = FileEntry(parent_doc.name)
            if parent_entry in files:
                files.remove(parent_entry)

            # promote Markdown document in directory as parent page in Confluence
            node = self._index_file(parent_doc)
            parent.add_child(node)
            parent = node

        for file in files:
            node = self._index_file(local_dir / Path(file.name))
            parent.add_child(node)

        for directory in directories:
            subdirectory = local_dir / Path(directory.name)
            self._index_directory(subdirectory, parent, Matcher(subdirectory, parent=matcher))

    def _index_file(self, path: Path) -> DocumentNode:
        """
        Indexes a single Markdown file.
        """

        LOGGER.info("Indexing file: %s", path)

        # extract information from a Markdown document found in a local directory.
        document = Scanner().read(path)
        props = document.properties
        if props.page_id is not None and props.folder_id is not None:
            raise ProcessorError(f"expected: only one of `page_id` and `folder_id` in {path}")
        if props.page_id is not None and props.content_type == "folder":
            raise ProcessorError(f"expected: `folder_id` instead of `page_id` for folder descriptor: {path}")
        if props.folder_id is not None and props.content_type == "page":
            raise ProcessorError(f"expected: `content_type: folder` or no `content_type` when using `folder_id` in {path}")

        is_folder = self.options.keep_hierarchy and (props.content_type == "folder" or props.folder_id is not None)
        if props.folder_id is not None and not self.options.keep_hierarchy:
            raise ProcessorError(f"expected: `keep_hierarchy` enabled when using `folder_id` in {path}")
        if is_folder:
            if path.name != "index.md":
                raise ProcessorError(f"expected: folder descriptor named `index.md`; got: {path}")
            if document.text and not document.text.isspace():
                raise ProcessorError(f"expected: folder descriptor with no Markdown body: {path}")

        title = props.title or (path.parent.name if is_folder else unique_title(document.text))
        if title is not None and props.title is None and not is_folder and self.options.converter.heading_anchors:
            _, title = heading_id_text(title)  # omit explicit identifier

        object_id: ConfluenceTypedID | None
        if props.page_id is not None:
            object_id = ConfluenceTypedID(props.page_id, ConfluenceContentType.PAGE)
        elif props.folder_id is not None:
            object_id = ConfluenceTypedID(props.folder_id, ConfluenceContentType.FOLDER)
        else:
            object_id = None

        return DocumentNode(
            absolute_path=path,
            object_id=object_id,
            content_type=ConfluenceContentType.FOLDER if is_folder else ConfluenceContentType.PAGE,
            space_key=props.space_key,
            title=title,
            synchronized=props.synchronized if props.synchronized is not None else True,
            users=user_references(document.text),
        )

    def _generate_hash(self, absolute_path: Path) -> str:
        """
        Computes a digest to be used as a unique string.
        """

        relative_path = absolute_path.relative_to(self.root_dir)
        hash = hashlib.md5(relative_path.as_posix().encode())
        return "".join(f"{c:x}" for c in hash.digest())


class ProcessorFactory:
    "Passes configuration options to a document processor."

    options: ProcessorOptions
    site: ConfluenceSiteMetadata

    def __init__(self, options: ProcessorOptions, site: ConfluenceSiteMetadata) -> None:
        self.options = options
        self.site = site

    @abstractmethod
    def create(self, root_dir: Path) -> Processor: ...


class DocumentProcessor:
    "Converts a single Markdown document or a directory of several Markdown documents."

    factory: ProcessorFactory

    def __init__(self, factory: ProcessorFactory) -> None:
        self.factory = factory

    def process(self, path: Path) -> None:
        """
        Processes a single Markdown file or a directory of Markdown files.
        """

        path = path.resolve(True)
        if path.is_dir():
            self.process_directory(path)
        elif path.is_file():
            self.process_page(path)
        else:
            raise ArgumentError(f"expected: valid file or directory path; got: {path}")

    def process_directory(self, local_dir: Path, root_dir: Path | None = None) -> None:
        """
        Recursively scans a directory hierarchy for Markdown files, and processes each, resolving cross-references.
        """

        local_dir = local_dir.resolve(True)
        if root_dir is None:
            root_dir = local_dir
        else:
            root_dir = root_dir.resolve(True)

        self.factory.create(root_dir).process_directory(local_dir)

    def process_page(self, path: Path, root_dir: Path | None = None) -> None:
        """
        Processes a single Markdown file.
        """

        path = path.resolve(True)
        if root_dir is None:
            root_dir = path.parent
        else:
            root_dir = root_dir.resolve(True)

        self.factory.create(root_dir).process_page(path)
