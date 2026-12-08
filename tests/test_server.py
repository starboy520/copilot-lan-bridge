from __future__ import annotations

import io
import unittest
from pathlib import Path
from typing import Any, AsyncIterator
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from copilot_lan_bridge.config import Settings
from copilot_lan_bridge.codex_catalog import CatalogError
from copilot_lan_bridge.server import create_app


def _json_payload(input_length: int) -> io.BytesIO:
    payload = io.BytesIO()
    payload.write(b'{"model":"gpt-test","input":"')
    block = b"x" * (1024**2)
    remaining = input_length
    while remaining:
        size = min(remaining, len(block))
        payload.write(block[:size])
        remaining -= size
    payload.write(b'"}')
    payload.seek(0)
    return payload


class FakeContent:
    async def iter_any(self) -> AsyncIterator[bytes]:
        yield b"event: response.output_text.delta\n"
        yield b'data: {"delta":"hello"}\n\n'


class FakeResponse:
    status = 200
    reason = "OK"
    headers = {"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
    content = FakeContent()

    def release(self) -> None:
        pass


class FakeGateway:
    def __init__(self) -> None:
        self.model_requests = 0
        self.response_requests = 0
        self.last_input_length = 0

    async def start(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def models(self) -> list[dict[str, Any]]:
        self.model_requests += 1
        return [
            {
                "id": "gpt-test",
                "name": "GPT Test",
                "supported_endpoints": ["/responses"],
            }
        ]

    async def open_response(self, body: dict[str, Any], accept: str) -> FakeResponse:
        self.response_requests += 1
        self.last_input_length = len(body.get("input", ""))
        return FakeResponse()


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.api_key = "test-key-containing-at-least-32-characters"
        settings = Settings(
            host="127.0.0.1",
            port=18787,
            api_key=self.api_key,
            auth_file=Path("unused-in-fake-gateway.json"),
        )
        self.gateway = FakeGateway()
        self.app = create_app(settings, gateway=self.gateway)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()

    async def asyncTearDown(self) -> None:
        await self.client.close()

    def authorization(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    async def test_health_is_available_without_credentials(self) -> None:
        response = await self.client.get("/health")
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.json(), {"status": "ok"})

    async def test_models_require_bridge_api_key(self) -> None:
        unauthorized = await self.client.get("/v1/models")
        self.assertEqual(unauthorized.status, 401)

        authorized = await self.client.get("/v1/models", headers=self.authorization())
        self.assertEqual(authorized.status, 200)
        document = await authorized.json()
        self.assertEqual([model["id"] for model in document["data"]], ["gpt-test"])

    async def test_responses_stream_is_passed_through(self) -> None:
        response = await self.client.post(
            "/v1/responses",
            headers={**self.authorization(), "Accept": "text/event-stream"},
            json={"model": "gpt-test", "input": "hello"},
        )

        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Content-Type"], "text/event-stream")
        self.assertEqual(
            await response.read(),
            b'event: response.output_text.delta\ndata: {"delta":"hello"}\n\n',
        )

    async def test_codex_catalog_uses_bridge_auth_and_preserves_native_metadata(self) -> None:
        native = {"slug": "gpt-test", "visibility": "list", "tool_mode": "code_mode_only"}
        with patch("copilot_lan_bridge.codex_catalog._load_bundled_catalog", return_value={"models": [native]}) as load:
            unauthorized = await self.client.get("/v1/codex/models")
            self.assertEqual(unauthorized.status, 401)
            load.assert_not_called()
            response = await self.client.get("/v1/codex/models?client_version=0.169.1", headers=self.authorization())
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.json(), {"models": [native]})
        self.assertEqual(response.headers["Cache-Control"], "no-cache")

    async def test_codex_catalog_returns_a_useful_error_when_metadata_is_unavailable(self) -> None:
        with patch("copilot_lan_bridge.codex_catalog._load_bundled_catalog", side_effect=CatalogError("Codex CLI was not found on PATH.")):
            response = await self.client.get("/v1/codex/models", headers=self.authorization())
        self.assertEqual(response.status, 502)
        self.assertEqual(await response.json(), {"error": {"message": "Codex CLI was not found on PATH."}})

    async def test_responses_accept_twelve_mib_payload_above_previous_limit(self) -> None:
        input_length = 12 * 1024**2
        response = await self.client.post(
            "/v1/responses",
            headers={**self.authorization(), "Content-Type": "application/json"},
            data=_json_payload(input_length),
        )

        self.assertEqual(response.status, 200)
        await response.read()
        self.assertEqual(self.gateway.response_requests, 1)
        self.assertEqual(self.gateway.last_input_length, input_length)

    async def test_responses_accept_payload_above_one_hundred_mib_without_body_size_limit(self) -> None:
        input_length = 100 * 1024**2 + 1
        response = await self.client.post(
            "/v1/responses",
            headers={**self.authorization(), "Content-Type": "application/json"},
            data=_json_payload(input_length),
        )

        self.assertEqual(response.status, 200)
        await response.read()
        self.assertEqual(self.gateway.model_requests, 1)
        self.assertEqual(self.gateway.response_requests, 1)
        self.assertEqual(self.gateway.last_input_length, input_length)


if __name__ == "__main__":
    unittest.main()
