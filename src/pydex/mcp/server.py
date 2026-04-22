"""Framed stdio JSON-RPC server for PyDex MCP surfaces."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from io import BufferedIOBase
from pathlib import Path
from typing import BinaryIO, TextIO, cast

from pydex._version import __version__
from pydex.mcp.models import MCPServerDescriptor
from pydex.mcp.service import MCP_SERVER_IDS, MCPService

_DEFAULT_PROTOCOL_VERSION = "2025-03-26"


@dataclass(frozen=True)
class MCPServerSession:
    """Serve one named PyDex MCP surface over stdio JSON-RPC."""

    server_id: str
    service: MCPService

    def run(
        self,
        *,
        input_stream: TextIO | BinaryIO | None = None,
        output_stream: TextIO | BinaryIO | None = None,
    ) -> None:
        """Serve JSON-RPC messages until EOF."""

        source = input_stream or cast(BinaryIO, sys.stdin.buffer)
        sink = output_stream or cast(BinaryIO, sys.stdout.buffer)
        while True:
            try:
                raw_request = self._read_request(source)
                if raw_request is None:
                    break
                request = json.loads(raw_request)
            except UnicodeDecodeError:
                self._emit(
                    sink,
                    _error_response(
                        None,
                        code=-32700,
                        message="Invalid JSON request: request bytes must be valid UTF-8.",
                    ),
                )
                continue
            except json.JSONDecodeError as exc:
                self._emit(
                    sink,
                    _error_response(
                        None,
                        code=-32700,
                        message=f"Invalid JSON request: {exc.msg}",
                    ),
                )
                continue
            response = self.handle_request(request)
            if response is not None:
                self._emit(sink, response)

    def handle_request(self, request: object) -> dict[str, object] | None:
        """Handle one JSON-RPC request and return a response when required."""

        if not isinstance(request, dict):
            return _error_response(
                None,
                code=-32600,
                message="JSON-RPC request must be an object.",
            )

        request_object = cast(dict[str, object], request)

        is_notification = "id" not in request_object
        raw_id: object = request_object.get("id")
        if is_notification:
            return None
        method = request_object.get("method")
        params_object = request_object.get("params", {})
        if not isinstance(method, str) or not method.strip():
            return _error_response(
                raw_id,
                code=-32600,
                message="JSON-RPC `method` must be a string.",
            )
        if params_object is None:
            params_object = {}
        if not isinstance(params_object, dict):
            return _error_response(
                raw_id,
                code=-32602,
                message="JSON-RPC `params` must be an object.",
            )
        params = cast(dict[str, object], params_object)

        if method == "notifications/initialized":
            return None
        if method == "ping":
            return _success_response(raw_id, {})
        if method == "initialize":
            requested_version = params.get("protocolVersion")
            protocol_version = (
                requested_version
                if isinstance(requested_version, str) and requested_version.strip()
                else _DEFAULT_PROTOCOL_VERSION
            )
            return _success_response(
                raw_id,
                {
                    "protocolVersion": protocol_version,
                    "serverInfo": {
                        "name": f"pydex-{self.server_id}",
                        "version": __version__,
                    },
                    "capabilities": {
                        "resources": {"listChanged": False},
                        "tools": {"listChanged": False},
                    },
                },
            )
        if method == "resources/list":
            descriptor = self._descriptor()
            return _success_response(
                raw_id,
                {"resources": [entry.as_resource() for entry in descriptor.resources]},
            )
        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri.strip():
                return _error_response(
                    raw_id,
                    code=-32602,
                    message="`resources/read` requires `uri`.",
                )
            try:
                payload = self.service.read_resource(self.server_id, uri)
            except ValueError as exc:
                return _error_response(raw_id, code=-32602, message=str(exc))
            return _success_response(
                raw_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(payload, indent=2, sort_keys=True),
                        }
                    ]
                },
            )
        if method == "tools/list":
            descriptor = self._descriptor()
            return _success_response(
                raw_id,
                {"tools": [entry.as_tool() for entry in descriptor.tools]},
            )
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments", {})
            if not isinstance(name, str) or not name.strip():
                return _error_response(raw_id, code=-32602, message="`tools/call` requires `name`.")
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                return _error_response(
                    raw_id,
                    code=-32602,
                    message="`tools/call.arguments` must be an object when provided.",
                )
            tool_arguments = cast(dict[str, object], arguments)
            try:
                payload = self.service.call_tool(self.server_id, name, tool_arguments)
            except ValueError as exc:
                return _error_response(raw_id, code=-32602, message=str(exc))
            return _success_response(
                raw_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(payload, indent=2, sort_keys=True),
                        }
                    ],
                    "structuredContent": payload,
                    "isError": False,
                },
            )
        return _error_response(raw_id, code=-32601, message=f"Method not found: {method}.")

    def _descriptor(self) -> MCPServerDescriptor:
        for entry in self.service.server_descriptors():
            if entry.server_id == self.server_id:
                return entry
        raise ValueError(f"Unknown MCP server: {self.server_id!r}.")

    def _read_request(self, source: TextIO | BinaryIO) -> str | None:
        """Read one framed or legacy line-delimited JSON-RPC payload."""

        while True:
            raw_line = source.readline()
            if raw_line in ("", b""):
                return None
            line = _decode_stream_chunk(raw_line)
            if line.strip():
                break
        if line.lower().startswith("content-length:"):
            headers = {"content-length": line.partition(":")[2].strip()}
            while True:
                header_line = source.readline()
                if header_line in ("", b""):
                    return None
                decoded_header = _decode_stream_chunk(header_line)
                if not decoded_header.strip():
                    break
                name, separator, value = decoded_header.partition(":")
                if separator:
                    headers[name.strip().lower()] = value.strip()
            try:
                content_length = int(headers["content-length"])
            except ValueError as exc:
                raise json.JSONDecodeError("Invalid Content-Length header.", line, 0) from exc
            body = source.read(content_length)
            if body in ("", b""):
                return None
            return _decode_stream_chunk(body)
        return line.strip()

    def _emit(self, sink: TextIO | BinaryIO, payload: dict[str, object]) -> None:
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        frame = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        if isinstance(sink, BufferedIOBase):
            cast(BufferedIOBase, sink).write(frame)
        else:
            cast(TextIO, sink).write(frame.decode("utf-8"))
        sink.flush()


def run_stdio_server(
    server_id: str,
    *,
    start: Path | None = None,
    input_stream: TextIO | BinaryIO | None = None,
    output_stream: TextIO | BinaryIO | None = None,
) -> None:
    """Run one named PyDex MCP server over stdio JSON-RPC."""

    if server_id not in MCP_SERVER_IDS:
        raise ValueError(f"Unknown MCP server: {server_id!r}.")
    session = MCPServerSession(server_id=server_id, service=MCPService(start))
    session.run(input_stream=input_stream, output_stream=output_stream)


def _success_response(request_id: object, result: dict[str, object]) -> dict[str, object]:
    """Return one JSON-RPC success response."""

    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error_response(
    request_id: object,
    *,
    code: int,
    message: str,
) -> dict[str, object]:
    """Return one JSON-RPC error response."""

    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _decode_stream_chunk(chunk: str | bytes) -> str:
    """Decode one text or byte stream chunk into a UTF-8 string."""

    if isinstance(chunk, bytes):
        return chunk.decode("utf-8")
    return chunk
