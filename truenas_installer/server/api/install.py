import asyncio
import copy
import dataclasses
import errno
import functools

from aiohttp_rpc.protocol import JsonRpcRequest

from truenas_installer.disks import list_disks
from truenas_installer.exception import InstallError
from truenas_installer.install import install as install_
from truenas_installer.serial import serial_sql
from truenas_installer.server.api.truenas_connect.cache import get_tnc_config
from truenas_installer.server.error import Error
from truenas_installer.server.method import method

__all__ = ["install"]


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Authentication:
    username: str
    password: str

    def __post_init__(self):
        if self.username not in ("truenas_admin", "root"):
            raise ValueError("params.authentication.username must be truenas_admin or root")

        if len(self.password) < 6:
            raise ValueError("params.authentication.password must be at least 6 characters long")


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Alias:
    type: str
    address: str
    netmask: int


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class NetworkInterface:
    name: str
    aliases: list[Alias] = dataclasses.field(default_factory=list)
    ipv4_dhcp: bool = False
    ipv6_auto: bool = False


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class PostInstall:
    network_interfaces: list[NetworkInterface] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class InstallParams:
    disks: list[str]
    set_pmbr: bool
    authentication: Authentication | None
    wipe_disks: list[str] = dataclasses.field(default_factory=list)
    post_install: PostInstall = dataclasses.field(default_factory=PostInstall)


@method(InstallParams, None)
async def install(context, params):
    """
    Performs system installation.

    `authentication.username` must be `truenas_admin` or `root`. `authentication.password` must be at least 6
    characters long.
    """
    disks = {disk.name: disk for disk in await list_disks()}

    try:
        destination_disks = [disks[disk_name] for disk_name in params["disks"]]
    except KeyError as e:
        raise Error(f"Disk {e.args[0]!r} does not exist", errno.EFAULT)

    try:
        wipe_disks = [disks[disk_name] for disk_name in params.get("wipe_disks", [])]
    except KeyError as e:
        raise Error(f"Disk {e.args[0]!r} does not exist", errno.EFAULT)

    post_install = copy.deepcopy(params.get("post_install") or {})
    post_install["tnc_config"] = get_tnc_config()

    try:
        await install_(
            destination_disks,
            wipe_disks,
            params["set_pmbr"],
            params["authentication"],
            post_install,
            await serial_sql(),
            functools.partial(callback, context.server),
        )
    except InstallError as e:
        context.server.installation_error = str(e)
        raise Error(e.message, errno.EFAULT)
    else:
        context.server.installation_completed = True


def callback(server, progress, message):
    request = server.json_serialize(
        JsonRpcRequest(
            "installation_progress",
            params=[{"progress": progress, "message": message}]
        ).dump()
    )

    for other in server.rcp_websockets:
        asyncio.ensure_future(other.send_str(request))
