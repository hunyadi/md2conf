"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ImageData:
    path: Path
    name: str
    description: str | None = None

    def __post_init__(self) -> None:
        if not self.path.is_file():
            raise ValueError(f"expected: absolute path to existing file; got: {self.path}")


@dataclass(frozen=True)
class EmbeddedFileData:
    data: bytes
    description: str | None = None


class AttachmentCatalog:
    "Maintains a list of files and binary data to be uploaded to Confluence as attachments."

    images: list[ImageData]
    embedded_files: dict[str, EmbeddedFileData]
    _names: dict[Path, str]

    def __init__(self) -> None:
        self.images = []
        self.embedded_files = {}
        self._names = {}

    def get_name(self, relative_path: Path) -> str:
        """
        Attachment name for a file, distinct from the names of other files on the same page.

        A digest of the path is added only if another file already has the name.
        """

        name = self._names.get(relative_path)
        if name is None:
            name = attachment_name(relative_path)
            if name in self._names.values():
                digest = hashlib.md5(relative_path.as_posix().encode("utf-8")).hexdigest()[:8]
                name = f"{Path(name).stem}_{digest}{Path(name).suffix}"
            self._names[relative_path] = name
        return name

    def add_image(self, data: ImageData) -> None:
        self.images.append(data)

    def add_embed(self, filename: str, data: EmbeddedFileData) -> None:
        self.embedded_files[filename] = data


_DISALLOWED_CHAR_REGEXP = re.compile(r"[^\-0-9A-Za-z_.]", re.UNICODE)


def attachment_name(ref: Path | str) -> str:
    """
    Safe name for use with attachment uploads.

    Mutates a relative path such that it meets Confluence's attachment naming requirements.

    Allowed characters:

    * Alphanumeric characters: 0-9, a-z, A-Z
    * Special characters: hyphen (-), underscore (_), period (.)
    """

    if isinstance(ref, Path):
        path = ref
    else:
        path = Path(ref)

    if path.drive or path.root:
        raise ValueError(f"required: relative path; got: {ref}")

    def replace_part(part: str) -> str:
        if part == "..":
            return "PAR"
        else:
            return _DISALLOWED_CHAR_REGEXP.sub("_", part)

    parts = [replace_part(p) for p in path.parts]
    return Path(*parts).as_posix().replace("/", "_")
