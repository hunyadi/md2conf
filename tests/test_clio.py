"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import sys
import unittest
from abc import ABC, abstractmethod
from argparse import ArgumentParser
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from io import StringIO
from pathlib import Path
from typing import Any, Final, Literal, NewType

from md2conf.clio import ConstantCapture, TypeConverter, add_arguments, boolean_option, composite_option, function_option, get_options, value_option


@dataclass
class CompositeOption:
    int_val: int = field(default=12, metadata=value_option("Help text for required integer option."))
    optional_int_val: int | None = field(default=None, metadata=value_option("Help text for integer option."))
    str_val: str = field(default="string", metadata=value_option("Help text for required string option."))
    optional_date_val: date | None = field(default=None, metadata=value_option("Help text for date option."))
    literal_val: Literal["one", "two", "three"] = field(
        default="two",
        metadata=value_option("Help text for choice option."),
    )
    untracked_val: str = "untracked"


@dataclass
class Options:
    bool_flag: bool = field(
        default=False,
        metadata=boolean_option(
            "Help text for the case when flag is enabled.",
            "Help text for the case when flag is disabled.",
        ),
    )
    untracked_value: str = "untracked"
    untracked_class: CompositeOption = field(default_factory=CompositeOption)


@dataclass
class NestedOptions(Options):
    nested: CompositeOption = field(default_factory=CompositeOption, metadata=composite_option())


@dataclass
class FlatOptions(Options):
    flat: CompositeOption = field(default_factory=CompositeOption, metadata=composite_option(flatten=True))


@dataclass
class FunctionOptions:
    bool_func: Callable[[bool], bool] = field(default=lambda x: x, metadata=function_option("Help text for required bool function option."))
    int_func: Callable[[int], int] = field(default=lambda x: x, metadata=function_option("Help text for required int function option."))
    date_func: Callable[[str], date] | None = field(default=None, metadata=function_option("Help text for date function option."))
    complex_func: Callable[[str], bool] | None = field(default=None, metadata=function_option("Help text for complex function option."))


_CONVERSIONS: Final[Sequence[tuple[type[Any], str, Any]]] = [
    (bool, "False", False),
    (bool, "1", True),
    (complex, "1+2j", complex(1, 2)),
    (date, "1989-10-23", date(1989, 10, 23)),
    (time, "12:34:56T+00:00", time(12, 34, 56, tzinfo=timezone.utc)),
    (datetime, "1989-10-23T12:34:56", datetime(1989, 10, 23, 12, 34, 56)),
    (float, "1.5", 1.5),
    (int, "23", 23),
    (str, "text", "text"),
    (Path, "path/to/file", Path("path/to/file")),
]


def _create_parser() -> ArgumentParser:
    if sys.version_info >= (3, 14):
        return ArgumentParser(color=False)
    else:
        return ArgumentParser()


class TestCommandLine(unittest.TestCase):
    def test_type_converter(self) -> None:
        for target_type, value, expected in _CONVERSIONS:
            with self.subTest(target_type=target_type):
                converter = TypeConverter(target_type)
                self.assertEqual(converter(value), expected)

    def test_type_converter_rejects_invalid_types(self) -> None:
        class NoArgument:
            def __init__(self) -> None:
                pass

        class TwoArguments:
            def __init__(self, value: str, other: str) -> None:
                pass

        class KeywordOnly:
            def __init__(self, *, value: str) -> None:
                pass

        class Abstract(ABC):
            @abstractmethod
            def method(self) -> None:
                pass

        for target_type in (
            None,
            Any,
            Literal["x"],
            int | str,
            list[int],
            Callable[[str], int],
            NoArgument,
            TwoArguments,
            KeywordOnly,
            Abstract,
            bytes,
            bytearray,
            memoryview,
            range,
            type,
        ):
            with self.subTest(target_type=target_type), self.assertRaises(TypeError):
                TypeConverter(target_type)

    def test_type_converter_custom_types(self) -> None:
        class Custom:
            def __init__(self, value: str) -> None:
                self.value = value

        self.assertEqual(TypeConverter(Custom)("text").value, "text")
        self.assertEqual(TypeConverter(NewType("Text", str))("text"), "text")
        with self.assertRaises(ValueError):
            TypeConverter(int)("text")

    def test_constant_capture(self) -> None:
        for return_type, value, expected in _CONVERSIONS:
            with self.subTest(return_type=return_type):
                capture = ConstantCapture(str, return_type)
                self.assertEqual(capture(value)("ignored"), expected)

        with self.assertRaises(ValueError):
            ConstantCapture(str, bool)("not-a-boolean")

    def test_hierarchical(self) -> None:
        parser = _create_parser()
        add_arguments(parser, NestedOptions)

        s = StringIO()
        parser.print_help(file=s)
        text = s.getvalue()
        self.assertIn("usage:", text)
        self.assertIn("options:", text)
        self.assertIn("--bool-flag", text)
        self.assertIn("--no-bool-flag", text)
        self.assertIn("--nested-str-val", text)
        self.assertIn("--nested-int-val INT", text)

        args = parser.parse_args(
            [
                "--nested-int-val=23",
                "--nested-optional-int-val=45",
                "--nested-str-val=text",
                "--nested-optional-date-val=1989-10-23",
                "--nested-literal-val=three",
                "--bool-flag",
            ]
        )
        options = get_options(args, NestedOptions)

        self.assertTrue(options.bool_flag)
        self.assertEqual(options.nested.int_val, 23)
        self.assertEqual(options.nested.optional_int_val, 45)
        self.assertEqual(options.nested.str_val, "text")
        self.assertEqual(options.nested.optional_date_val, date(1989, 10, 23))
        self.assertEqual(options.nested.literal_val, "three")
        self.assertEqual(options.nested.untracked_val, "untracked")

    def test_flat(self) -> None:
        parser = _create_parser()
        add_arguments(parser, FlatOptions)

        s = StringIO()
        parser.print_help(file=s)
        text = s.getvalue()
        self.assertIn("usage:", text)
        self.assertIn("options:", text)
        self.assertIn("--bool-flag", text)
        self.assertIn("--no-bool-flag", text)
        self.assertIn("--int-val INT", text)

        args = parser.parse_args(
            [
                "--int-val=23",
                "--optional-int-val=45",
                "--str-val=text",
                "--literal-val=three",
                "--bool-flag",
            ]
        )
        options = get_options(args, FlatOptions)

        self.assertTrue(options.bool_flag)
        self.assertEqual(options.flat.int_val, 23)
        self.assertEqual(options.flat.optional_int_val, 45)
        self.assertEqual(options.flat.str_val, "text")
        self.assertEqual(options.flat.literal_val, "three")
        self.assertEqual(options.flat.untracked_val, "untracked")

    def test_function(self) -> None:
        parser = ArgumentParser()
        add_arguments(parser, FunctionOptions)

        args = parser.parse_args(
            [
                "--bool-func=true",
                "--int-func=12",
                "--date-func=1989-10-23",
            ]
        )
        options = get_options(args, FunctionOptions)

        self.assertTrue(callable(options.bool_func))
        self.assertEqual(options.bool_func(True), True)
        self.assertEqual(options.bool_func(False), True)
        self.assertTrue(callable(options.int_func))
        self.assertEqual(options.int_func(0), 12)
        self.assertEqual(options.int_func(2026), 12)
        self.assertTrue(callable(options.date_func))
        self.assertIsNotNone(options.date_func)
        if options.date_func is not None:
            self.assertEqual(options.date_func("ignore"), date(1989, 10, 23))
        self.assertIsNone(options.complex_func)


if __name__ == "__main__":
    unittest.main()
