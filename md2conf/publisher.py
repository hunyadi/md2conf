"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import hashlib
import logging
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Final, overload

from . import __version__
from .api_base import ConfluenceSession, path_or_data
from .api_types import (
    ConfluenceCommentStatus,
    ConfluenceContentProperty,
    ConfluenceContentState,
    ConfluenceContentType,
    ConfluenceLabel,
    ConfluencePage,
    ConfluenceStatus,
    ConfluenceTypedID,
)
from .attachment import attachment_name
from .coalesce import coalesce_json
from .collection import ConfluenceUserCollection
from .comment import MergeResult, merge_comments, remove_comments
from .compatibility import LiteralString, override, path_relative_to
from .converter import ConfluenceDocument, apply_generated_by_template, get_orderless_elements, get_volatile_attributes, get_volatile_elements
from .csf import ElementType, elements_from_string, elements_to_string
from .environment import ArgumentError, ConfluenceAPIVersionMismatch, PageError
from .metadata import ConfluencePageMetadata
from .options import ConfluencePageID, ProcessorOptions
from .options_converter import ConverterOptions
from .order import sort_items_in_order
from .processor import DocumentNode, DocumentProcessor, Node, Processor, ProcessorFactory
from .serializer import json_to_object, object_to_json, object_to_json_payload
from .xml import ElementComparatorOptions, is_xml_equal

LOGGER = logging.getLogger(__name__)


CONTENT_PROPERTY_TAG: Final[str] = "md2conf"


class _MissingType:
    "Represents a missing value."

    pass


_MissingDefault: Final[_MissingType] = _MissingType()


class ParentCatalog:
    "Maintains a catalog of child-parent relationships."

    _api: ConfluenceSession
    _child_to_parent: dict[ConfluenceTypedID, ConfluenceTypedID | None]
    _parent_to_children: dict[str, dict[str, int]]
    _known: set[ConfluenceTypedID]

    def __init__(self, api: ConfluenceSession) -> None:
        self._api = api
        self._child_to_parent = {}
        self._parent_to_children = {}
        self._known = set()

    def add_known(self, object_id: ConfluenceTypedID) -> None:
        """
        Adds a new well-known page such as the root page or a page paired with a Markdown file using an explicit page ID.
        """

        self._known.add(object_id)

    def add_parent(self, *, object_id: ConfluenceTypedID, parent_id: ConfluenceTypedID | None, position: int | None) -> None:
        """
        Adds a new child-parent relationship.

        This method is useful to persist information acquired by a previous API call.
        """

        self._child_to_parent[object_id] = parent_id
        if parent_id is not None and position is not None:
            children = self._parent_to_children.setdefault(parent_id.id, {})
            children[object_id.id] = position

    def get_tree(self) -> dict[str, list[str]]:
        """
        Maps each parent page to a list of its direct children.
        """

        tree: dict[str, list[str]] = {}
        for parent_id, children_positions in self._parent_to_children.items():
            children: list[str] = []
            for _, child in sorted((position, child) for child, position in children_positions.items()):
                children.append(child)
            tree[parent_id] = children
        return tree

    def is_traceable(self, object_id: ConfluenceTypedID) -> bool:
        """
        Verifies if a page traces back to a well-known root page.

        :param object_id: The page or folder to check.
        """

        if object_id in self._known:
            return True

        known_parent_id = self._child_to_parent.get(object_id, _MissingDefault)
        if not isinstance(known_parent_id, _MissingType):
            parent_id = known_parent_id
        else:
            parent_id, position = self._api.get_object_parent_position(object_id)
            self._child_to_parent[object_id] = parent_id
            if parent_id is not None and position is not None:
                children = self._parent_to_children.setdefault(parent_id.id, {})
                children[object_id.id] = position

        if parent_id is None:
            return False

        return self.is_traceable(parent_id)


@dataclass(frozen=True)
class ConfluenceMarkdownTag:
    """
    Captures information used to synchronize the Markdown source file with the Confluence target page.

    :param page_version: Confluence page version number when the page was last synchronized.
    :param source_digest: MD5 hash computed from the Markdown source file.
    """

    page_version: int
    source_digest: str

    def __post_init__(self) -> None:
        if self.page_version < 1:
            raise ValueError(f"expected: page version >= 1; got: {self.page_version}")


@dataclass
class AggregateOptions(ConverterOptions):
    """
    Options that impact the Confluence Storage Format output that is synchronized.

    :param generated_by: Text to use as the generated-by prompt (or `None` to omit a prompt).
    """

    generated_by: str | None = None

    @classmethod
    def create(cls, relative_path: Path, options: ConverterOptions, generated_by: str | None) -> "AggregateOptions":
        field_names = {f.name for f in fields(ConverterOptions)}
        field_values = {name: getattr(options, name) for name in field_names}

        if generated_by is not None:
            generated_by = apply_generated_by_template(generated_by, relative_path)

        return cls(**field_values, generated_by=generated_by)


class DocumentHasher:
    """
    Quickly determines whether a page needs to be synchronized.

    Aggregates input that impact the Confluence Storage Format output that is synchronized.
    """

    version: LiteralString
    options: AggregateOptions
    absolute_path: Path

    def __init__(self, version: LiteralString, options: AggregateOptions, absolute_path: Path) -> None:
        """
        Initializes a new document hasher instance.

        :param version: Semantic version string of the library that is generating the hash.
            Used to capture behavior changes across library versions.
        :param options: User-configured options that impact the Confluence Storage Format output.
        :param absolute_path: Absolute path to the Markdown source file.
        """

        self.version = version
        self.options = options
        self.absolute_path = absolute_path

    def digest(self) -> str:
        m = hashlib.md5()
        m.update(self.version.encode("utf-8"))
        m.update(b"\n")
        m.update(object_to_json_payload(self.options))
        m.update(b"\n")
        m.update(self.absolute_path.read_bytes())
        return m.hexdigest()


class SynchronizingProcessor(Processor):
    """
    Synchronizes a single Markdown page or a directory of Markdown pages with Confluence.
    """

    api: ConfluenceSession

    def __init__(self, api: ConfluenceSession, options: ProcessorOptions, root_dir: Path) -> None:
        """
        Initializes a new processor instance.

        :param api: Holds information about an open session to a Confluence server.
        :param options: Options that control the generated page content.
        :param root_dir: File system directory that acts as topmost root node.
        """

        super().__init__(options, api.site, root_dir)
        self.api = api

    @override
    def check_documents(self, root: Node) -> None:
        """Verifies documents before any remote objects are synchronized."""

        super().check_documents(root)
        if not self.api.supports_folders:
            for node in root.all():
                if node.is_folder:
                    raise ConfluenceAPIVersionMismatch(f"expected: folders enabled when synchronizing {node.absolute_path}")

    @override
    def _synchronize_structure(self, tree: DocumentNode) -> dict[str, list[str]]:
        """
        Creates the cross-reference index and synchronizes the directory tree structure with the Confluence page hierarchy.

        Creates new Confluence pages as necessary, e.g. if no page is linked in the Markdown document, or no page is found with lookup by page title.

        Updates the original Markdown document to add tags to associate the document with its corresponding Confluence page.
        """

        topmost_id: ConfluenceTypedID | None = None
        if tree.object_id is not None:
            match tree.object_id.type:
                case ConfluenceContentType.PAGE:
                    page = self.api.get_page_properties(tree.object_id.page_id)
                    topmost_id = page.parent
                case ConfluenceContentType.FOLDER:
                    folder = self.api.get_folder_properties(tree.object_id.folder_id)
                    topmost_id = folder.parent
                case _:
                    raise PageError(f"unsupported content type {tree.object_id.type.value} when synchronizing {tree.absolute_path}")
        elif self.options.root_page is not None:
            # explicit parameter value
            topmost_id = ConfluenceTypedID(self.options.root_page, ConfluenceContentType.PAGE)
        elif self.site.space_key is not None:
            # infer root page from space key
            topmost_id = ConfluenceTypedID(self.api.get_homepage_id(self.api.space_key_to_id(self.site.space_key)), ConfluenceContentType.PAGE)

        if topmost_id is None:
            raise PageError(f"expected: root page ID in options, or explicit page ID in {tree.absolute_path}")

        catalog = ParentCatalog(self.api)
        catalog.add_known(topmost_id)
        self._synchronize_subtree(tree, topmost_id, catalog)
        return catalog.get_tree()

    @override
    def _synchronize_order(self, tree: DocumentNode, parent_to_children: dict[str, list[str]]) -> None:
        """
        Recursively arranges child pages of a parent page in the same order as files in their parent directory.
        """

        if tree.object_id is None:
            return  # not associated with a page
        parent_id = tree.object_id.id

        # get order of child pages
        local_order: list[str] = []
        for child in tree.children():
            if child.object_id is None:
                continue
            # Confluence exposes an API for moving pages relative to pages, but no equivalent operation for folders.
            if child.object_id.type is ConfluenceContentType.PAGE:
                local_order.append(child.object_id.page_id)
        if not local_order:
            return  # nothing to sort

        child_pages = parent_to_children.get(parent_id)
        if child_pages:
            # rearrange direct child pages with minimal moves
            def index_of(page_id: str) -> int:
                return local_order.index(page_id)

            def insert_before(page_id: str, ref_id: str) -> None:
                self.api.move_page(page_id, "before", ref_id)

            def insert_after(page_id: str, ref_id: str) -> None:
                self.api.move_page(page_id, "after", ref_id)

            remote_order = [child_id for child_id in child_pages if child_id in local_order]
            sort_items_in_order(remote_order, key=index_of, insert_before=insert_before, insert_after=insert_after)

        # rearrange nested children recursively
        for child in tree.children():
            self._synchronize_order(child, parent_to_children)

    @override
    def _synchronize_users(self, users: set[tuple[str, str]]) -> ConfluenceUserCollection:
        """
        Fetches Confluence user account IDs.
        """

        user_metadata = ConfluenceUserCollection()
        for email, name in users:
            if email in user_metadata:
                continue

            remote_users = self.api.get_users(name)
            for remote_user in remote_users:
                if remote_user.email is None:
                    continue
                if remote_user.email == email:
                    user_metadata.add(email, remote_user.accountId)
        return user_metadata

    def _synchronize_subtree(self, node: DocumentNode, parent_id: ConfluenceTypedID, catalog: ParentCatalog) -> None:
        """Routes a document node to the synchronization logic for its content type."""

        match node.content_type:
            case ConfluenceContentType.PAGE:
                self._synchronize_page_subtree(node, parent_id, catalog)
            case ConfluenceContentType.FOLDER:
                self._synchronize_folder_subtree(node, parent_id, catalog)
            case _:
                raise PageError(f"unsupported content type {node.content_type.value} when synchronizing {node.absolute_path}")

    def _synchronize_page_subtree(self, node: DocumentNode, parent_id: ConfluenceTypedID, catalog: ParentCatalog) -> None:
        """Associates a Markdown document with a Confluence page."""

        if node.object_id is not None:
            # verify if page exists
            page = self.api.get_page_properties(node.object_id.page_id)
            catalog.add_known(page.typed_id)
            catalog.add_parent(object_id=page.typed_id, parent_id=page.parent, position=page.position)
            update = False
        else:
            if node.title is not None:
                # use title extracted from source metadata
                title = node.title
            else:
                # assign an auto-generated title
                digest = self._generate_hash(node.absolute_path)
                title = f"{node.absolute_path.stem} [{digest}]"

            title = self._get_extended_title(title)

            # look up page by (possibly auto-generated) title
            page = self.api.get_or_create_page(title, parent_id)
            catalog.add_parent(object_id=page.typed_id, parent_id=page.parent, position=page.position)

            match page.status:
                case ConfluenceStatus.CURRENT | ConfluenceStatus.DRAFT:
                    pass
                case _:
                    # user has archived, trashed or deleted a page with this (possibly auto-generated) title
                    raise PageError(f"unable to update page with ID {page.id} and status {page.status.value} when synchronizing {node.absolute_path}")

            if not catalog.is_traceable(page.typed_id):
                raise PageError(
                    f"expected: page with ID {page.id} to be a descendant of the root page or one of the pages paired with a Markdown file using an explicit "
                    f"page ID when synchronizing {node.absolute_path}"
                )

            update = True

        space_key = self.api.space_id_to_key(page.spaceId)
        if update and not self.options.skip_update and node.synchronized:
            self._update_markdown(
                node.absolute_path,
                object_id=page.id,
                object_type=ConfluenceContentType.PAGE,
                space_key=space_key,
            )

        data = ConfluencePageMetadata(
            page_id=page.id,
            space_key=space_key,
            title=page.title,
            synchronized=node.synchronized,
        )
        self.page_metadata.add(node.absolute_path, data)
        node.object_id = page.typed_id

        for child_node in node.children():
            self._synchronize_subtree(child_node, page.typed_id, catalog)

    def _synchronize_folder_subtree(self, node: DocumentNode, parent_id: ConfluenceTypedID, catalog: ParentCatalog) -> None:
        """Associates a metadata-only index document with a Confluence folder."""

        if node.object_id is not None:
            folder = self.api.get_folder_properties(node.object_id.folder_id)
            catalog.add_known(folder.typed_id)
            catalog.add_parent(object_id=folder.typed_id, parent_id=folder.parent, position=folder.position)
            update = False
        else:
            title = self._get_extended_title(node.title or node.absolute_path.parent.name)
            folder = self.api.get_or_create_folder(title, parent_id)
            catalog.add_parent(object_id=folder.typed_id, parent_id=folder.parent, position=folder.position)
            if folder.status != ConfluenceStatus.CURRENT:
                raise PageError(f"unable to use folder with ID {folder.id} and status {folder.status.value} when synchronizing {node.absolute_path}")
            if not catalog.is_traceable(folder.typed_id):
                raise PageError(
                    f"expected: folder with ID {folder.id} to be a descendant of the root page or one of the objects paired with a Markdown file using an "
                    f"explicit ID when synchronizing {node.absolute_path}"
                )
            update = True

        space_key = self.api.space_id_to_key(folder.spaceId)
        if update and not self.options.skip_update and node.synchronized:
            self._update_markdown(
                node.absolute_path,
                object_id=folder.id,
                object_type=ConfluenceContentType.FOLDER,
                space_key=space_key,
            )

        node.object_id = folder.typed_id
        for child_node in node.children():
            self._synchronize_subtree(child_node, folder.typed_id, catalog)

    @override
    def _update_page(self, page_id: ConfluencePageID, document: ConfluenceDocument, path: Path) -> None:
        """
        Saves a new version of a Confluence document.

        Invokes Confluence REST API to persist the new version.
        """

        # generate page storage format content
        root = document.root

        # compute hash to help detect if document content or conversion options have changed
        source_digest = DocumentHasher(
            __version__,
            AggregateOptions.create(path.relative_to(self.root_dir), self.options.converter, self.options.generated_by),
            path,
        ).digest()

        # set Confluence title based on Markdown content
        title = self._get_unique_title(document, path)

        # fetch existing page
        page = self.api.get_page(page_id)
        prop = self.api.get_content_property_for_page(page_id, CONTENT_PROPERTY_TAG)
        source_tag: ConfluenceMarkdownTag | None = None
        if prop is not None:
            try:
                source_tag = json_to_object(ConfluenceMarkdownTag, prop.value)
                LOGGER.debug("Page with ID %s has last synchronized version of %d and hash of %s", page.id, source_tag.page_version, source_tag.source_digest)
            except Exception:
                pass

        # capture content state since updating the body or content properties clears it
        content_state: ConfluenceContentState | None = None
        if self.options.keep_state:
            content_state = self.api.get_content_state(page.id)

        # keep existing Confluence title if cannot infer meaningful title from Markdown source
        if not title:  # empty or `None`
            title = page.title

        # discard comments
        tree_with_comments = elements_from_string(page.content)
        tree_without_comments = remove_comments(tree_with_comments)

        # check if page has any changes
        if has_changes := self._has_changes(page, source_tag, title, tree_without_comments, root, source_digest):
            if source_tag is not None and page.version.number != source_tag.page_version:
                LOGGER.warning("Page with ID %s has been edited since last synchronized: %s", page.id, page.title)
                if not self.options.overwrite:
                    return

            # check if page has open inline comments
            match self.options.comments:
                case "keep":
                    match merge_comments(
                        root,
                        tree_with_comments,
                        ElementComparatorOptions(
                            skip_attributes=get_volatile_attributes(),
                            skip_elements=get_volatile_elements(),
                            orderless_elements=get_orderless_elements(),
                        ),
                    ):
                        case MergeResult.UNCHANGED:
                            LOGGER.debug("No comments found on page with ID %s: %s", page.id, page.title)
                        case MergeResult.MERGED:
                            LOGGER.debug("All comments fully merged on page with ID %s: %s", page.id, page.title)
                        case MergeResult.INCOMPATIBLE:
                            LOGGER.warning("Some comments discarded on page with ID %s: %s", page.id, page.title)
                case "remove":
                    pass
                case "check-open":
                    comments = [
                        comment
                        for comment in self.api.get_comments(page.id)
                        if comment.resolutionStatus in (ConfluenceCommentStatus.OPEN, ConfluenceCommentStatus.REOPENED)
                    ]
                    if len(comments) > 0:
                        LOGGER.warning("Page with ID %s has open inline comments: %s", page.id, page.title)
                        return

        # fetch list of existing attachments
        attachments: dict[str, str] = {}
        for attachment in self.api.get_attachments(page_id):
            attachments[attachment.title] = attachment.id

        # attachment names synchronized in this pass; a document may reference the same image
        # several times, and each reference must see the attachment ID the first one used
        synchronized: set[str] = set()

        # update attachments with relative path
        base_path = path.parent
        for image_data in document.images:
            name = attachment_name(path_relative_to(image_data.path, base_path))
            if name in synchronized:
                continue
            self._synchronize_attachment(
                page_id,
                attachments.get(name),
                name,
                attachment_path=image_data.path,
                comment=image_data.description,
            )
            synchronized.add(name)

        # update attachments with embedded content
        for name, file_data in document.embedded_files.items():
            if name in synchronized:
                continue
            self._synchronize_attachment(
                page_id,
                attachments.get(name),
                name,
                raw_data=file_data.data,
                comment=file_data.description,
            )
            synchronized.add(name)

        # delete attachments no longer referenced
        if self.options.attachment_sync == "full":
            for name, attachment_id in attachments.items():
                if name in synchronized:
                    continue
                self.api.delete_attachment(attachment_id)

        # synchronize page if page has any changes
        if has_changes:
            content = elements_to_string(root)
            LOGGER.debug("Generated Confluence Storage Format document:\n%s", content)

            version = page.version.number + 1
            relative_path = path_relative_to(path, self.root_dir)
            if self.options.version_message is not None:
                message = self.options.version_message(relative_path)
            else:
                message = f"Synchronized by md2conf from Markdown file: {relative_path}"
            self.api.update_page(page.id, content, title=title, version=version, message=message)
        else:
            version = page.version.number

        # update page labels
        if document.labels is not None:
            self.api.update_labels(
                page.id,
                [ConfluenceLabel(name=label, prefix="global") for label in document.labels],
            )

        if self.options.keep_state and content_state is not None:
            # account for version increment triggered by setting content state to ensure next synchronization pass does not detect a change
            version += 1

        # update content properties
        target_tag = ConfluenceMarkdownTag(version, source_digest)
        props = [ConfluenceContentProperty(CONTENT_PROPERTY_TAG, object_to_json(target_tag))]
        properties = coalesce_json(document.properties, self.global_properties)
        if properties is not None:
            props.extend(ConfluenceContentProperty(key, value) for key, value in properties.items())
            self.api.update_content_properties_for_page(page.id, props)
        else:
            if source_tag is None or source_tag != target_tag:
                self.api.update_content_properties_for_page(page.id, props, keep_existing=True)

        if self.options.keep_state and content_state is not None:
            # re-apply content state last to avoid clearing it when updating the body or content properties
            self.api.set_content_state(page.id, content_state)

    @overload
    def _synchronize_attachment(
        self, page_id: str, attachment_id: str | None, attachment_name: str, *, attachment_path: Path | None = None, comment: str | None = None
    ) -> None: ...

    @overload
    def _synchronize_attachment(
        self, page_id: str, attachment_id: str | None, attachment_name: str, *, raw_data: bytes | None = None, comment: str | None = None
    ) -> None: ...

    def _synchronize_attachment(
        self,
        page_id: str,
        attachment_id: str | None,
        attachment_name: str,
        *,
        attachment_path: Path | None = None,
        raw_data: bytes | None = None,
        comment: str | None = None,
    ) -> None:
        """Synchronizes an attachment using a checksum when the API supports content properties."""

        path_or_data(attachment_path=attachment_path, raw_data=raw_data)

        if self.options.attachment_sync == "create" and attachment_id is not None:
            LOGGER.info("Leaving existing attachment unchanged: %s", attachment_name)
            return

        if self.api.supports_attachment_content_properties:
            digest = hashlib.md5()
            if attachment_path is not None:
                if not attachment_path.is_file():
                    raise PageError(f"file not found: {attachment_path}")
                with attachment_path.open("rb") as attachment_file:
                    while chunk := attachment_file.read(1024 * 1024):
                        digest.update(chunk)
            elif raw_data is not None:
                digest.update(raw_data)
            else:
                raise AssertionError("parameter match not exhaustive")

            source_digest = digest.hexdigest()
            if attachment_id is not None:
                property = self.api.get_content_property_for_attachment(attachment_id, CONTENT_PROPERTY_TAG)
                if property is not None and property.value == source_digest:
                    LOGGER.info("Up-to-date attachment (matching checksum): %s", attachment_name)
                    return

            force = True
        else:
            force = False

        if attachment_path is not None:
            self.api.upload_attachment(page_id, attachment_name, attachment_path=attachment_path, comment=comment, force=force)
        elif raw_data is not None:
            self.api.upload_attachment(page_id, attachment_name, raw_data=raw_data, comment=comment, force=force)

        if self.api.supports_attachment_content_properties:
            attachment = self.api.get_attachment_by_name(page_id, attachment_name)
            self.api.update_content_property_for_attachment(
                attachment.id,
                ConfluenceContentProperty(CONTENT_PROPERTY_TAG, source_digest),  # pyright: ignore[reportPossiblyUnboundVariable]
            )

    def _has_changes(
        self, page: ConfluencePage, tag: ConfluenceMarkdownTag | None, title: str, tree: ElementType, root: ElementType, source_digest: str
    ) -> bool:
        """
        True if the Confluence Storage Format content generated from the Markdown source file differs from the Confluence target page content.

        :param page: Page fetched from Confluence.
        :param tag: Meta-information about the page stored alongside the page in Confluence.
        :param title: String to set the Confluence page title to.
        :param tree: XML tree fetched from Confluence but pruned of inline comment markers.
        :param root: XML tree generated from the Markdown source file.
        :param source_digest: Digest generated from the Markdown source.
        :returns: True if the Confluence page and the Markdown source differ.
        """

        if page.title != title:
            LOGGER.info("Detected page with new title: %s", page.id)
            return True

        if tag is not None and tag.source_digest == source_digest and tag.page_version == page.version.number:
            LOGGER.info("Up-to-date page (matching checksum): %s", page.id)
            return False

        # visit XML nodes recursively
        if is_xml_equal(
            root,
            tree,
            ElementComparatorOptions(
                skip_attributes=get_volatile_attributes(),
                skip_elements=get_volatile_elements(),
                orderless_elements=get_orderless_elements(),
            ),
        ):
            LOGGER.info("Up-to-date page (unchanged content): %s", page.id)
            return False

        LOGGER.info("Detected page with updated content: %s", page.id)
        return True

    def _get_extended_title(self, title: str) -> str:
        """
        Returns a title with the title prefix applied (if any).
        """

        if self.options.title_prefix is not None:
            return f"{self.options.title_prefix} {title}"
        else:
            return title

    def _get_unique_title(self, document: ConfluenceDocument, path: Path) -> str | None:
        """
        Determines the (new) document title to assign to the Confluence page.

        Ensures that the title is unique across the Confluence space.
        """

        # document has no title (neither in front-matter nor as unique top-level heading)
        if document.title is None:
            return None

        # add configured title prefix
        title = self._get_extended_title(document.title)

        # compare current document title with title discovered during directory traversal
        meta = self.page_metadata.get(path)
        if meta is not None and meta.title != title:
            # title has changed, check if new title is available
            page_id = self.api.page_exists(title, space_id=self.api.space_key_to_id(meta.space_key))
            if page_id is not None:
                LOGGER.info("Unrelated Confluence page with ID %s has the same inferred title as the Markdown file: %s", page_id, path)
                return None

        return title

    def _update_markdown(self, path: Path, *, object_id: str, object_type: ConfluenceContentType, space_key: str) -> None:
        """
        Writes the Confluence object ID and space key at the beginning of the Markdown file.
        """

        document = path.read_text(encoding="utf-8")

        # keep byte order mark (if any) at the beginning of the file
        byte_order_mark = "\ufeff" if document.startswith("\ufeff") else ""
        document = document.removeprefix(byte_order_mark)

        # Insert identifiers after optional front-matter, preserving it as author-managed metadata.
        index = 0
        if document.startswith("---\n"):
            closing_marker = "\n---"
            closing_index = document.find(closing_marker, 4)
        elif document.startswith("<!--\n"):
            closing_marker = "\n-->"
            closing_index = document.find(closing_marker, 5)
        else:
            closing_index = -1

        if closing_index >= 0:
            index = closing_index + len(closing_marker)  # pyright: ignore[reportPossiblyUnboundVariable]
            if document[index : index + 1] == "\n":
                index += 1

        match object_type:
            case ConfluenceContentType.PAGE:
                identifier = "confluence-page-id"
            case ConfluenceContentType.FOLDER:
                identifier = "confluence-folder-id"
            case _:
                raise ArgumentError(f"unsupported Confluence object type for Markdown metadata: {object_type.value}")

        metadata = f"<!-- {identifier}: {object_id} -->\n<!-- confluence-space-key: {space_key} -->\n"
        document = f"{byte_order_mark}{document[:index]}{metadata}{document[index:]}"
        path.write_text(document, encoding="utf-8")


class SynchronizingProcessorFactory(ProcessorFactory):
    api: ConfluenceSession

    def __init__(self, api: ConfluenceSession, options: ProcessorOptions) -> None:
        super().__init__(options, api.site)
        self.api = api

    def create(self, root_dir: Path) -> Processor:
        return SynchronizingProcessor(self.api, self.options, root_dir)


class Publisher(DocumentProcessor):
    """
    The entry point for Markdown to Confluence conversion.

    This class communicates with Confluence REST API, generating and synchronizing Confluence Storage Format XHTML
    files and attachments.

    This is the class instantiated by the command-line application.
    """

    def __init__(self, api: ConfluenceSession, options: ProcessorOptions) -> None:
        super().__init__(SynchronizingProcessorFactory(api, options))
