# -*- coding=utf-8 -*-
import dataclasses
import json
import textwrap
import typing

from truenas_installer.server.method import methods

__all__ = ["generate_api_doc"]


def generate_api_doc():
    print("# API Specification")
    print()
    print("This API uses JSON-RPC 2.0: https://www.jsonrpc.org/specification")
    print()

    print("# Server methods")
    print()
    for method in sorted(methods.values(), key=lambda method: method.name):
        print(f"## {method.name}")
        print()
        print(textwrap.dedent(method.fn.__doc__).strip())
        print()
        if method.params is not None:
            print("### Parameters")
            print()
            print(textwrap.indent(params_doc(method.params), "    "))
            print()
        if method.result_schema is not None:
            print("### Result jsonschema")
            print()
            print(textwrap.indent(json.dumps(method.result_schema, indent=2), "    "))
            print()

    print("# Client methods")
    print()
    print("## installation_progress")
    print()
    print("Server calls this method on the client to report installation progress. This method will only be called ")
    print("after the client initiates system installation and before the server reports its result.")
    print()
    print("### Parameter jsonschema")
    print()
    print(textwrap.indent(json.dumps({
        "type": "object",
        "properties": {
            "progress": {"type": "number"},
            "message": {"type": "text"},
        },
    }, indent=2), "    "))
    print()


def params_doc(tp):
    classes = list(dict.fromkeys(nested_dataclasses(tp)))
    if not classes:
        return type_name(tp)

    blocks = []
    for cls in classes:
        hints = typing.get_type_hints(cls)
        lines = [cls.__name__]
        for field in dataclasses.fields(cls):
            optional = field.default is not dataclasses.MISSING or field.default_factory is not dataclasses.MISSING
            lines.append(f"  {field.name}: {type_name(hints[field.name])}{' (optional)' if optional else ''}")

        blocks.append("\n".join(lines))

    return "\n\n".join(blocks)


def nested_dataclasses(tp):
    if dataclasses.is_dataclass(tp):
        yield tp
        for hint in typing.get_type_hints(tp).values():
            yield from nested_dataclasses(hint)

    for arg in typing.get_args(tp):
        yield from nested_dataclasses(arg)


def type_name(tp):
    if typing.get_origin(tp) is list:
        return f"list[{type_name(typing.get_args(tp)[0])}]"

    if args := typing.get_args(tp):
        return " | ".join(type_name(arg) for arg in args)

    return "None" if tp is type(None) else tp.__name__
