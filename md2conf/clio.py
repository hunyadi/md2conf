"""
Publish Markdown files to Confluence wiki.

Copyright 2022-2026, Levente Hunyadi

:see: https://github.com/hunyadi/md2conf
"""

import inspect
import re
from argparse import ArgumentParser, Namespace
from collections.abc import Callable
from dataclasses import MISSING, Field, dataclass, fields, is_dataclass
from datetime import date, datetime, time
from types import NoneType, UnionType
from typing import Any, Literal, NewType, TypeVar, Union, cast, get_args, get_origin

from .compatibility import LiteralString


class BaseOption:
    @staticmethod
    def field_name() -> str:
        return "argument"


@dataclass(frozen=True)
class BooleanOption(BaseOption):
    true_text: LiteralString
    false_text: LiteralString


def boolean_option(true_text: LiteralString, false_text: LiteralString) -> dict[str, Any]:
    "Identifies a command-line argument as a boolean (on/off) flag."

    return {BaseOption.field_name(): BooleanOption(true_text, false_text)}


@dataclass(frozen=True)
class ValueOption(BaseOption):
    text: LiteralString


def value_option(text: LiteralString) -> dict[str, Any]:
    "Identifies a command-line argument as an option that assigns a value."

    return {BaseOption.field_name(): ValueOption(text)}


@dataclass(frozen=True)
class NullableOption(BaseOption):
    value_text: LiteralString
    omit_text: LiteralString


def nullable_option(value_text: LiteralString, omit_text: LiteralString) -> dict[str, Any]:
    "Identifies a command-line argument as an option that sets or un-sets a value."

    return {BaseOption.field_name(): NullableOption(value_text, omit_text)}


@dataclass(frozen=True)
class FunctionOption(BaseOption):
    text: LiteralString


def function_option(text: LiteralString) -> dict[str, Any]:
    "Identifies a command-line argument as an option that takes a function."

    return {BaseOption.field_name(): FunctionOption(text)}


@dataclass(frozen=True)
class CompositeOption(BaseOption):
    """
    Determines how a data-class populates command-line arguments.

    :param flatten: True if members of the data-class are populated as if they were defined in the encapsulating class.
    """

    flatten: bool


def composite_option(flatten: bool = False) -> dict[str, Any]:
    "Identifies a command-line argument as a data-class that needs to be unnested."

    return {BaseOption.field_name(): CompositeOption(flatten)}


T = TypeVar("T")


def _get_metadata(field: Field[Any], tp: type[T]) -> T:
    attrs = field.metadata.get(BaseOption.field_name())
    if attrs is None:
        raise TypeError(f"expected: object of type {tp.__name__}; got: None")
    if not isinstance(attrs, tp):
        raise TypeError(f"expected: object of type {tp.__name__}; got: {attrs}")
    return attrs


def _get_metavar(field_type: Any) -> str | None:
    "Returns a descriptive name for the argument in usage messages."

    if isinstance(field_type, (NewType, type)):
        return title_to_upper(field_type.__name__)  # type: ignore[union-attr]
    else:
        return None


def _get_type_repr(tp: Any) -> str:
    if isinstance(tp, (NewType, type)):
        return tp.__name__
    else:
        return "Any"


# inserts underscore before capital letters that follow lowercase letters or digits
_TITLE_TO_SNAKE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def title_to_upper(name: str) -> str:
    snake = _TITLE_TO_SNAKE.sub("_", name)
    return snake.upper()


class TypeConverter:
    """
    Converts a string to a value of the specified target type.

    Built-in targets are limited to known string-compatible types. Constructor signatures are checked when available,
    but custom constructors may still reject a string at runtime.
    """

    target_type: Any  # TypeForm[Any]

    def __init__(self, target_type: Any) -> None:
        if get_origin(target_type) is Callable:
            raise TypeError(f"expected: non-callable as argument type; got: {target_type}")
        elif target_type is Any or not isinstance(target_type, (type, NewType)) or inspect.isabstract(target_type):
            raise TypeError(f"expected: concrete type as argument type; got: {target_type}")
        elif isinstance(target_type, type) and target_type.__module__ == "builtins":
            if target_type not in (bool, complex, dict, enumerate, float, frozenset, int, list, set, slice, str, tuple, zip):
                raise TypeError(f"expected: built-in type accepting a string; got: {target_type}")
        elif target_type in (date, datetime, time):
            pass
        else:
            try:
                signature = inspect.signature(target_type)
            except (TypeError, ValueError):
                # some extension types do not expose a constructor signature
                pass
            else:
                try:
                    signature.bind("")
                except TypeError as exc:
                    raise TypeError(f"expected: type accepting one positional argument; got: {target_type}") from exc
        self.target_type = target_type

    def __call__(self, value: str) -> Any:
        target_type = self.target_type
        if target_type is bool:
            match value.casefold():
                case "true" | "1":
                    return True
                case "false" | "0":
                    return False
                case _:
                    raise ValueError(f"invalid boolean value: {value!r}")
        elif target_type is datetime:
            return datetime.fromisoformat(value)
        elif target_type is date:
            return date.fromisoformat(value)
        elif target_type is time:
            return time.fromisoformat(value)
        else:
            return target_type(value)

    def __repr__(self) -> str:
        return _get_type_repr(self.target_type)


class ConstantCapture:
    "Converts a string to a callable that returns that value."

    param_type: Any  # TypeForm[Any]
    return_type: Any  # TypeForm[Any]

    def __init__(self, param_type: Any, return_type: Any) -> None:
        self.param_type = param_type
        self.return_type = return_type

    def __call__(self, value: str) -> Callable[[Any], Any]:
        converter = TypeConverter(self.return_type)
        constant = converter(value)
        return lambda _: constant

    def __repr__(self) -> str:
        param_type = _get_type_repr(self.param_type)
        return_type = _get_type_repr(self.return_type)
        return f"Callable[[{param_type}], {return_type}]"


class _OptionTreeVisitor:
    "Adds arguments to a command-line argument parser by recursively visiting fields of a composite type."

    parser: ArgumentParser
    prefixes: list[str]

    def __init__(self, parser: ArgumentParser) -> None:
        self.parser = parser
        self.prefixes = []

    def _get_arg_name(self, arg_name: str) -> str:
        return f"--{'-'.join([*self.prefixes, arg_name])}"

    def _get_field_name(self, field_name: str) -> str:
        return "_".join([*self.prefixes, field_name])

    def _add_boolean_field(self, field: Field[Any]) -> None:
        arg_name = field.name.replace("_", "-")
        bool_opt = _get_metadata(field, BooleanOption)
        true_text = bool_opt.true_text
        if field.default is True:
            true_text += " (default)"
        self.parser.add_argument(
            self._get_arg_name(arg_name),
            dest=self._get_field_name(field.name),
            action="store_true",
            default=field.default,
            help=true_text,
        )
        if arg_name.startswith("skip-"):
            inverse_arg_name = "keep-" + arg_name.removeprefix("skip-")
        elif arg_name.startswith("keep-"):
            inverse_arg_name = "skip-" + arg_name.removeprefix("keep-")
        else:
            inverse_arg_name = f"no-{arg_name}"
        false_text = bool_opt.false_text
        if field.default is False:
            false_text += " (default)"
        self.parser.add_argument(
            self._get_arg_name(inverse_arg_name),
            dest=self._get_field_name(field.name),
            action="store_false",
            help=false_text,
        )

    def _add_value_field(self, field: Field[Any], field_type: Any) -> None:
        arg_name = field.name.replace("_", "-")
        value_opt = _get_metadata(field, ValueOption)
        help_text = value_opt.text
        if field.default is not MISSING and field.default is not None:
            help_text += f" (default: {field.default!s})"
        metavar = _get_metavar(field_type)
        self.parser.add_argument(
            self._get_arg_name(arg_name),
            dest=self._get_field_name(field.name),
            default=field.default,
            type=TypeConverter(field_type),
            help=help_text,
            metavar=metavar,
        )

    def _add_nullable_field(self, field: Field[Any], field_type: Any) -> None:
        arg_name = field.name.replace("_", "-")
        value_opt = _get_metadata(field, NullableOption)
        value_help_text = value_opt.value_text
        if field.default is not MISSING and field.default is not None:
            value_help_text += f" (default: {field.default!s})"
        metavar = _get_metavar(field_type)
        self.parser.add_argument(
            self._get_arg_name(arg_name),
            dest=self._get_field_name(field.name),
            default=field.default,
            type=TypeConverter(field_type),
            help=value_help_text,
            metavar=metavar,
        )
        omit_help_text = value_opt.omit_text
        if field.default is not MISSING and field.default is None:
            omit_help_text += " (default)"
        self.parser.add_argument(
            self._get_arg_name(f"no-{arg_name}"),
            dest=self._get_field_name(field.name),
            action="store_const",
            const=None,
            help=omit_help_text,
        )

    def _add_function_field(self, field: Field[Any], field_type: Any) -> None:
        if get_origin(field_type) is not Callable:
            raise TypeError(f"expected: `Callable[[...], R]` as argument type; got: {field_type}")
        arg_name = field.name.replace("_", "-")
        func_opt = _get_metadata(field, FunctionOption)
        help_text = func_opt.text
        default = field.default
        if default is not MISSING and default is not None:
            help_text += f" (default: {default!s})"
        args = get_args(field_type)
        param_types, return_type = args
        if len(param_types) != 1:
            raise TypeError(f"expected: `Callable[[T], R]` with a single parameter; got: {len(param_types)}")
        (param_type,) = param_types
        metavar = _get_metavar(return_type)

        def return_default(_: Any) -> Any:
            return default

        self.parser.add_argument(
            self._get_arg_name(arg_name),
            dest=self._get_field_name(field.name),
            default=return_default if default is not MISSING and default is not None else field.default,
            type=ConstantCapture(param_type, return_type),
            help=help_text,
            metavar=metavar,
        )

    def _add_composite_field(self, field: Field[Any], field_type: Any) -> None:
        arg_name = field.name.replace("_", "-")
        composite_opt = _get_metadata(field, CompositeOption)
        if not composite_opt.flatten:
            self.prefixes.append(arg_name)
        self.add_arguments(field_type)
        if not composite_opt.flatten:
            self.prefixes.pop()

    def _add_field_as_argument(self, field: Field[Any]) -> None:
        attrs = field.metadata.get(BaseOption.field_name())
        if attrs is None:
            return

        arg_name = field.name.replace("_", "-")
        if field.type is bool:
            self._add_boolean_field(field)
            return

        origin = get_origin(field.type)
        if origin is Literal:
            value_opt = _get_metadata(field, ValueOption)
            value_text = value_opt.text
            if field.default is not MISSING and field.default is not None:
                value_text += f" (default: {field.default!s})"
            self.parser.add_argument(
                self._get_arg_name(arg_name),
                dest=self._get_field_name(field.name),
                choices=get_args(field.type),
                default=field.default,
                help=value_text,
            )

        elif origin is Callable:
            self._add_function_field(field, field.type)

        elif origin is Union or origin is UnionType:
            union_types = list(get_args(field.type))
            if len(union_types) != 2 or NoneType not in union_types:
                raise TypeError(f"expected: `T` or `T | None` as argument type; got: {field.type}")
            union_types.remove(NoneType)
            required_type = union_types.pop()

            match attrs:
                case ValueOption():
                    self._add_value_field(field, required_type)
                case NullableOption():
                    self._add_nullable_field(field, required_type)
                case FunctionOption():
                    self._add_function_field(field, required_type)
                case None:
                    raise TypeError(f"expected: object of type {ValueOption.__name__} or {NullableOption.__name__} or {FunctionOption.__name__}; got: None")
                case _:
                    raise TypeError(f"expected: object of type {ValueOption.__name__} or {NullableOption.__name__} or {FunctionOption.__name__}; got: {attrs}")

        elif isinstance(field.type, type):
            if hasattr(field.type, "__dataclass_fields__"):
                self._add_composite_field(field, field.type)
            else:
                self._add_value_field(field, field.type)

        else:
            raise TypeError(f"expected: known argument type; got: {field.type}")

    def add_arguments(self, options_type: type[Any]) -> None:
        if is_dataclass(options_type):
            for field in fields(options_type):
                self._add_field_as_argument(field)


def add_arguments(parser: ArgumentParser, options_type: type[Any]) -> None:
    """
    Adds arguments to a command-line argument parser.

    :param parser: A command-line argument parser.
    :param options_type: A data-class type that encapsulates configuration options.
    """

    _OptionTreeVisitor(parser).add_arguments(options_type)


def _get_options(args: Namespace, options_type: type[T], prefixes: tuple[str, ...]) -> T:
    params: dict[str, Any] = {}
    if is_dataclass(options_type):  # always true, condition included for type checkers
        for field in fields(options_type):
            field_type = field.type
            field_prefixes = (*prefixes, field.name)
            attrs = field.metadata.get(BaseOption.field_name())
            match attrs:
                case BooleanOption() | ValueOption() | NullableOption() | FunctionOption():
                    field_param = getattr(args, "_".join(field_prefixes), MISSING)
                    if field_param is not MISSING:
                        params[field.name] = field_param
                case CompositeOption():
                    if not isinstance(field_type, type) or not is_dataclass(field_type):
                        raise TypeError(f"expected: data-class for {CompositeOption.__name__}; got: {field_type}")
                    nested_prefixes = prefixes if attrs.flatten else field_prefixes
                    params[field.name] = _get_options(args, field_type, nested_prefixes)
                case None:
                    continue
                case _:
                    raise TypeError(f"expected: command-line argument option; got: {attrs}")
    return options_type(**params)


def get_options(args: Namespace, options_type: type[T]) -> T:
    """
    Extracts configuration options from command-line arguments acquired by an argument parser.

    :param args: Arguments acquired by a command-line argument parser.
    :param options_type: A data-class type that encapsulates configuration options.
    :returns: Configuration options as a data-class instance.
    """

    if not is_dataclass(options_type):
        raise TypeError(f"expected: data-class as argument target; got: {type(options_type).__name__}")
    return _get_options(args, cast(type[T], options_type), ())
