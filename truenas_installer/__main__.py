import argparse
import asyncio
import json

from truenas_pydmi.reader import read_dmi

from .installer import Installer
from .installer_menu import InstallerMenu
from .server import InstallerRPCServer
from .server.doc import generate_api_doc


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--doc", action="store_true")
    parser.add_argument("--server", action="store_true")
    args = parser.parse_args()

    with open("/etc/version") as f:
        version = f.read().strip()

    vendor = "TrueNAS"
    try:
        with open("/data/.vendor") as f:
            vendor = json.loads(f.read()).get("name", "TrueNAS")
    except Exception:
        pass

    tn_model = read_dmi().tn_model

    installer = Installer(version, vendor, tn_model)

    if args.doc:
        generate_api_doc()
    elif args.server:
        asyncio.run(InstallerRPCServer(installer).serve(8080))
    else:
        loop = asyncio.get_event_loop()
        loop.create_task(InstallerMenu(installer).run())
        loop.run_forever()


if __name__ == "__main__":
    main()
