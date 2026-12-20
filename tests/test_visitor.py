"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import unittest

import lxml.etree as ET

from md2conf.converter import ElementAction, NodeVisitor
from md2conf.csf import ElementType


class TestNodeVisitor(unittest.TestCase):
    def test_mutates_in_source_order(self) -> None:
        class Visitor(NodeVisitor):
            def __init__(self) -> None:
                self.visited: list[str] = []

            def transform(self, child: ElementType) -> ElementType | ElementAction:
                if not isinstance(child.tag, str):
                    raise ValueError("expected an element with a string tag")
                self.visited.append(child.tag)
                if child.tag == "replace":
                    return child[0]
                if child.tag == "remove":
                    return ElementAction.REMOVE
                return ElementAction.RECURSE

        root = ET.fromstring("<root>start<keep><inside/></keep>A<replace><lifted/></replace>B<remove/>C<last/>end</root>")
        visitor = Visitor()
        visitor.visit(root)

        self.assertEqual(visitor.visited, ["keep", "inside", "replace", "remove", "last"])
        self.assertEqual(ET.tostring(root, encoding="unicode"), "<root>start<keep><inside/></keep>A<lifted/>BC<last/>end</root>")


if __name__ == "__main__":
    unittest.main()
