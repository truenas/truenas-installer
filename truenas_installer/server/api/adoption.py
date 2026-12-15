import errno
import secrets
import weakref

from truenas_installer.server.error import Error
from truenas_installer.server.method import method

__all__ = ["is_adopted", "adopt", "authenticate", "needs_authentication"]

access_key = None
authenticated_connections = weakref.WeakSet()


@method(None, {"type": "boolean"})
async def is_adopted(context):
    """
    Returns `true` if the system in question is “adopted”, false otherwise.

    The system is “adopted” when the adopt method is called. Subsequent connections to the system must call the
    `authenticate` method before trying to do anything else.
    """

    return access_key is not None


@method(None, {"type": "string"})
async def adopt(context):
    """
    “Adopt” the system. It will return an access key that must be used to authenticate on this system when
    re-connecting.
    """

    global access_key

    if access_key is not None:
        raise Error("System is already adopted")

    access_key = secrets.token_urlsafe(32)

    authenticated_connections.add(context.connection)

    return access_key


@method(str, None)
async def authenticate(context, key):
    """
    Authenticate the connection on the “adopted” system.
    """

    global access_key

    if access_key is None:
        raise Error("The system is not adopted")

    if key != access_key:
        raise Error("Invalid access key", errno.EINVAL)

    authenticated_connections.add(context.connection)

    return True


def needs_authentication(method_name, connection):
    return (
        access_key is not None and
        method_name not in ["is_adopted", "authenticate"] and
        connection not in authenticated_connections
    )
