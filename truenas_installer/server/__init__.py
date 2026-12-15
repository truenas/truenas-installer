import asyncio
import errno
import json
import logging

import truenas_installer.server.api  # noqa
from truenas_installer.server.api.adoption import needs_authentication
from truenas_installer.websocket import accept
from .error import Error
from .method import Context, methods

__all__ = ["InstallerRPCServer"]

logger = logging.getLogger(__name__)

# JSON-RPC 2.0 error codes. The messages are the ones that aiohttp-rpc sent.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


class RPCError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def error_response(request_id, error):
    response = {"id": request_id, "jsonrpc": "2.0", "error": {"code": error.code, "message": error.message}}
    if error.data is not None:
        response["error"]["data"] = error.data
    return response


class InstallerRPCServer:
    def __init__(self, installer):
        self.installer = installer
        self.configured_tnc = False
        self.installation_completed = False
        self.installation_error = None
        self.connections = set()
        self.tasks = set()

    async def serve(self, port):
        server = await asyncio.start_server(self.handle_connection, "0.0.0.0", port)
        async with server:
            await server.serve_forever()

    async def handle_connection(self, reader, writer):
        try:
            if (connection := await accept(reader, writer, "/ws")) is None:
                return

            self.connections.add(connection)
            try:
                async for message in connection.messages():
                    # Each call runs in its own task, so that a long call like `install` does not stop the others.
                    task = asyncio.create_task(self.handle_message(connection, message))
                    self.tasks.add(task)
                    task.add_done_callback(self.tasks.discard)
            finally:
                self.connections.discard(connection)
        finally:
            writer.close()

    def notify(self, method, params):
        message = json.dumps({"method": method, "jsonrpc": "2.0", "params": [params]})
        for connection in self.connections:
            connection.send(message)

    async def handle_message(self, connection, message):
        if (response := await self.dispatch(connection, message)) is not None:
            connection.send(json.dumps(response, default=repr))

    async def dispatch(self, connection, message):
        try:
            request = json.loads(message)
        except json.JSONDecodeError as e:
            return error_response(None, RPCError(PARSE_ERROR, f"json.decoder.JSONDecodeError: {e}"))

        if isinstance(request, dict):
            return await self.dispatch_request(connection, request)
        if isinstance(request, list):
            if not request:
                return error_response(None, RPCError(INVALID_REQUEST, "The JSON sent is not a valid Request object."))
            responses = await asyncio.gather(*(self.dispatch_request(connection, item) for item in request))
            return [response for response in responses if response is not None] or None
        return error_response(None, RPCError(INVALID_REQUEST, "Data must be a dict or an list."))

    async def dispatch_request(self, connection, request):
        if not isinstance(request, dict):
            return error_response(None, RPCError(INVALID_REQUEST, "Data must be a dict."))
        if not {"method", "jsonrpc"} <= request.keys():
            error = RPCError(INVALID_REQUEST, 'The request must contain "method" and "jsonrpc".')
            return error_response(request.get("id"), error)
        if request["jsonrpc"] != "2.0":
            return error_response(request.get("id"), RPCError(INVALID_REQUEST, 'Only version "2.0" is supported.'))

        request_id = request.get("id")
        method_name = request["method"]
        try:
            if needs_authentication(method_name, connection):
                raise RPCError(INVALID_PARAMS, "You must authenticate before making this call", {"errno": errno.EACCES})
            if not isinstance(method_name, str) or (method := methods.get(method_name)) is None:
                raise RPCError(METHOD_NOT_FOUND, "The method does not exist / is not available.")
            try:
                result = await method.call(Context(self, connection), request.get("params", []))
            except Error as e:
                raise RPCError(INVALID_PARAMS, e.text, {"errno": errno.errorcode.get(e.code)})
            except Exception:
                logger.error("Unhandled exception", exc_info=True)
                raise RPCError(INTERNAL_ERROR, "Internal JSON-RPC error.")
        except RPCError as e:
            response = error_response(request_id, e)
        else:
            response = {"id": request_id, "jsonrpc": "2.0", "result": result}

        # A request without an id is a notification and gets no response.
        return None if request_id is None else response
