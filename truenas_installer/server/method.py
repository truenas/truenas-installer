# -*- coding=utf-8 -*-
from dataclasses import dataclass
import errno
import logging

from truenas_installer.params import parse
from truenas_installer.server.error import Error

logger = logging.getLogger(__name__)

__all__ = ["methods", "method"]

methods = {}


@dataclass
class Context:
    server: object
    connection: object


class Method:
    def __init__(self, name, params, result_schema, fn):
        self.name = name
        self.params = params
        self.result_schema = result_schema
        self.fn = fn

    async def call(self, context, params):
        if not isinstance(params, list):
            raise Error("Parameters must be a list", errno.EINVAL)

        args = (context,)

        if self.params is not None:
            if len(params) != 1:
                raise Error(f"1 parameter required, found {len(params)}", errno.EINVAL)

            param = params[0]
            try:
                parse(self.params, param)
            except ValueError as e:
                raise Error(str(e), errno.EINVAL)

            args += (param,)
        else:
            if len(params) != 0:
                raise Error(f"0 parameters required, found {len(params)}", errno.EINVAL)

        return await self.fn(*args)


def method(params, result_schema):
    def wrapper(fn):
        name = fn.__name__

        if name in methods:
            raise RuntimeError(f"Method {name!r} is already registered")

        methods[name] = Method(name, params, result_schema, fn)
        return fn

    return wrapper
