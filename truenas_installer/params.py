import dataclasses
import types
import typing

__all__ = ["parse"]


def parse(tp, value, path="params"):
    """
    Check that `value` decoded from JSON matches `tp` and return it built as `tp`.

    `tp` can be `str`, `bool`, `int`, a dataclass, `list[X]` or `X | None`. A dataclass field that has a default is
    optional. Raises `ValueError` when `value` does not match.
    """
    origin = typing.get_origin(tp)
    if origin in (typing.Union, types.UnionType):
        if value is None and type(None) in typing.get_args(tp):
            return None

        (tp,) = [arg for arg in typing.get_args(tp) if arg is not type(None)]
        return parse(tp, value, path)

    if origin is list:
        if not isinstance(value, list):
            raise ValueError(f"{path} must be a list")

        (item_tp,) = typing.get_args(tp)
        return [parse(item_tp, item, f"{path}[{i}]") for i, item in enumerate(value)]

    if dataclasses.is_dataclass(tp):
        if not isinstance(value, dict):
            raise ValueError(f"{path} must be an object")

        fields = {field.name: field for field in dataclasses.fields(tp)}
        for key in value:
            if key not in fields:
                raise ValueError(f"{path}.{key} is not a known field")

        hints = typing.get_type_hints(tp)
        kwargs = {}
        for name, field in fields.items():
            if name in value:
                kwargs[name] = parse(hints[name], value[name], f"{path}.{name}")
            elif field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING:
                raise ValueError(f"{path}.{name} is required")

        return tp(**kwargs)

    # `type() is` instead of `isinstance()` because `True` is an instance of `int`
    if type(value) is not tp:
        raise ValueError(f"{path} must be of type {tp.__name__}")

    return value
