"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

from collections.abc import Mapping
from typing import Final

_EMOJI_TO_EMOTICON: Final[Mapping[str, str]] = {
    "grinning": "laugh",
    "heart": "heart",
    "slight_frown": "sad",
    "slight_smile": "smile",
    "stuck_out_tongue": "cheeky",
    "thumbsdown": "thumbs-down",  # spellchecker: disable-line
    "thumbsup": "thumbs-up",  # spellchecker: disable-line
    "wink": "wink",
}


def emoji_to_emoticon(shortname: str) -> str:
    return _EMOJI_TO_EMOTICON.get(shortname) or "blue-star"
