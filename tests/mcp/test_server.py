"""JSON-RPC server tests for the standalone PyDex MCP surfaces."""

from __future__ import annotations

import json
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any, cast

import pytest

from pydex.mcp.server import MCPServerSession, run_stdio_server
from pydex.mcp.service import MCPService
from tests.mcp.conftest import write_minimal_mcp_project


def _as_dict(payload: object) -> dict[str, Any]:
    """Return a dictionary cast for typed test assertions."""

    return cast(dict[str, Any], payload)


def _framed_request(payload: dict[str, Any]) -> str:
    """Render one Content-Length framed request for stdio tests."""

    body = json.dumps(payload, separators=(",", ":"))
    return f"Content-Length: {len(body.encode('utf-8'))}\r\n\r\n{body}"


def _framed_payloads(raw_output: str | bytes) -> list[dict[str, Any]]:
    """Decode framed stdio JSON-RPC responses from the server output."""

    payloads: list[dict[str, Any]] = []
    remaining = raw_output.decode("utf-8") if isinstance(raw_output, bytes) else raw_output
    while remaining:
        header, separator, rest = remaining.partition("\r\n\r\n")
        assert separator
        content_length = int(header.split(":", maxsplit=1)[1].strip())
        body = rest[:content_length]
        payloads.append(json.loads(body))
        remaining = rest[content_length:]
    return payloads


def test_memory_state_server_handles_initialize_resources_and_tools(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The memory-state server should expose initialize, list, and tool contracts."""

    monkeypatch.chdir(mcp_repo)
    session = MCPServerSession(server_id="memory-state", service=MCPService())

    initialize = session.handle_request(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    )
    resources = session.handle_request({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})
    tools = session.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    ping = session.handle_request({"jsonrpc": "2.0", "id": 4, "method": "ping"})

    assert initialize is not None
    initialize_payload = _as_dict(initialize)
    assert initialize_payload["result"]["serverInfo"]["name"] == "pydex-memory-state"
    assert resources is not None
    resources_payload = _as_dict(resources)
    assert len(resources_payload["result"]["resources"]) == 5
    assert tools is not None
    tools_payload = _as_dict(tools)
    assert {entry["name"] for entry in tools_payload["result"]["tools"]} == {
        "snapshot",
        "work_packet",
    }
    assert ping == {"jsonrpc": "2.0", "id": 4, "result": {}}


def test_repo_intel_server_reads_resources_and_calls_tools(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The repo-intel server should render resource reads and filtered tool calls."""

    monkeypatch.chdir(mcp_repo)
    session = MCPServerSession(server_id="repo-intel", service=MCPService())

    read_response = session.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "resources/read",
            "params": {"uri": "pydex://repo/harness-summary"},
        }
    )
    tool_response = session.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "repo_entities", "arguments": {"entity_id": "mcp-service"}},
        }
    )

    assert read_response is not None
    read_payload = json.loads(_as_dict(read_response)["result"]["contents"][0]["text"])
    assert "uv run pytest tests/mcp -q --no-cov" in read_payload["commands"]
    assert tool_response is not None
    tool_payload = _as_dict(tool_response)
    assert tool_payload["result"]["structuredContent"]["entities"][0]["entity_id"] == "mcp-service"


def test_stdio_server_emits_parse_and_request_errors(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stdio server should emit bounded JSON-RPC errors for bad input."""

    monkeypatch.chdir(mcp_repo)
    input_stream = StringIO(
        "not-json\n"
        + _framed_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "work_packet", "arguments": {}},
            }
        )
        + _framed_request({"jsonrpc": "2.0", "id": 2, "method": "missing/method"})
    )
    output_stream = StringIO()

    run_stdio_server(
        "memory-state",
        start=mcp_repo,
        input_stream=input_stream,
        output_stream=output_stream,
    )

    payloads = _framed_payloads(output_stream.getvalue())
    assert payloads[0]["error"]["code"] == -32700
    assert payloads[1]["error"]["code"] == -32602
    assert payloads[2]["error"]["code"] == -32601


def test_stdio_server_returns_parse_error_for_invalid_utf8_frame(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed UTF-8 frame bodies should return JSON-RPC parse errors instead of crashing."""

    monkeypatch.chdir(mcp_repo)
    body = b"\xff"
    input_stream = BytesIO(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
    output_stream = BytesIO()

    run_stdio_server(
        "memory-state",
        start=mcp_repo,
        input_stream=input_stream,
        output_stream=output_stream,
    )

    payloads = _framed_payloads(output_stream.getvalue())
    assert payloads[0]["error"]["code"] == -32700


def test_run_stdio_server_rejects_unknown_server(mcp_repo: Path) -> None:
    """Unknown server ids should fail before entering the stdio loop."""

    with pytest.raises(ValueError):
        run_stdio_server("not-real", start=mcp_repo)


def test_server_handles_non_object_notifications_and_bad_params(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The JSON-RPC handler should reject malformed requests and ignore init notifications."""

    monkeypatch.chdir(mcp_repo)
    session = MCPServerSession(server_id="memory-state", service=MCPService())

    invalid_request = _as_dict(session.handle_request("not-an-object"))
    assert invalid_request["error"]["code"] == -32600
    empty_method = _as_dict(
        session.handle_request({"jsonrpc": "2.0", "id": 1, "method": "", "params": {}})
    )
    assert (
        empty_method["error"]["code"]
        == -32600
    )
    initialize = _as_dict(
        session.handle_request({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": None})
    )
    assert (
        initialize["result"]["protocolVersion"]
        == "2025-03-26"
    )
    assert session.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert session.handle_request({"jsonrpc": "2.0", "method": "ping"}) is None
    assert session.handle_request({"jsonrpc": "2.0", "method": "resources/list"}) is None
    assert session.handle_request({"jsonrpc": "2.0", "method": "tools/list"}) is None
    assert session.handle_request({"jsonrpc": "2.0", "method": "", "params": {}}) is None
    assert (
        session.handle_request(
            {
                "jsonrpc": "2.0",
                "method": "tools/call",
                "params": {"name": "snapshot", "arguments": []},
            }
        )
        is None
    )


def test_server_validates_resource_and_tool_requests(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resource and tool requests should fail cleanly when params are invalid."""

    monkeypatch.chdir(mcp_repo)
    session = MCPServerSession(server_id="memory-state", service=MCPService())

    missing_uri = _as_dict(
        session.handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "resources/read", "params": {}}
        )
    )
    assert (
        missing_uri["error"]["code"]
        == -32602
    )
    missing_resource = _as_dict(
        session.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "resources/read",
                "params": {"uri": "pydex://memory/missing"},
            }
        )
    )
    assert (
        missing_resource["error"]["code"]
        == -32602
    )
    missing_name = _as_dict(
        session.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "", "arguments": {}},
            }
        )
    )
    assert (
        missing_name["error"]["code"]
        == -32602
    )
    bad_arguments = _as_dict(
        session.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "snapshot", "arguments": []},
            }
        )
    )
    assert (
        bad_arguments["error"]["code"]
        == -32602
    )


def test_stdio_server_returns_protocol_error_for_malformed_runtime_state(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed canonical state should return a JSON-RPC error instead of crashing the session."""

    monkeypatch.chdir(mcp_repo)
    repo_map_path = mcp_repo / ".pydex" / "state" / "repo-map.jsonl"
    repo_map_path.write_text("{not json}\n", encoding="utf-8")
    input_stream = StringIO(
        _framed_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "resources/read",
                "params": {"uri": "pydex://repo/entities"},
            }
        )
    )
    output_stream = StringIO()

    run_stdio_server(
        "repo-intel",
        start=mcp_repo,
        input_stream=input_stream,
        output_stream=output_stream,
    )

    payloads = _framed_payloads(output_stream.getvalue())
    assert payloads[0]["error"]["code"] == -32602


def test_stdio_server_returns_protocol_error_for_missing_repo_intel_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing canonical runtime state should fail closed for repo-intel requests."""

    write_minimal_mcp_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    input_stream = StringIO(
        _framed_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "resources/read",
                "params": {"uri": "pydex://repo/entities"},
            }
        )
    )
    output_stream = StringIO()

    run_stdio_server(
        "repo-intel",
        start=tmp_path,
        input_stream=input_stream,
        output_stream=output_stream,
    )

    payloads = _framed_payloads(output_stream.getvalue())
    assert payloads[0]["error"]["code"] == -32602

    input_stream = StringIO(
        _framed_request(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "resources/read",
                "params": {"uri": "pydex://repo/runtime-layout"},
            }
        )
    )
    output_stream = StringIO()

    run_stdio_server(
        "repo-intel",
        start=tmp_path,
        input_stream=input_stream,
        output_stream=output_stream,
    )

    payloads = _framed_payloads(output_stream.getvalue())
    assert payloads[0]["error"]["code"] == -32602
