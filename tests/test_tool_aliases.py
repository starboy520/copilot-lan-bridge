from __future__ import annotations

import copy
import json
import unittest

from copilot_lan_bridge.chat_requests import ConversionError, custom_tool_names, responses_to_chat, tool_name_map
from copilot_lan_bridge.chat_responses import response_from_chat, stream_from_chat


NAMESPACE = "mcp_apps_codex_" + "integration_" * 3
FUNCTION = "retrieve_remote_document_and_metadata"
CUSTOM = "execute_remote_query_and_return_text"


def request_body() -> dict:
    return {
        "model": "gemini-test",
        "tools": [{"type": "namespace", "name": NAMESPACE, "description": "Remote connector", "tools": [
            {"type": "function", "name": FUNCTION, "parameters": {"type": "object"}},
            {"type": "custom", "name": CUSTOM, "format": {"type": "text"}},
        ]}],
        "input": [
            {"role": "user", "content": "Read the report"},
            {"type": "function_call", "namespace": NAMESPACE, "name": FUNCTION,
             "call_id": "c1", "arguments": '{"query":"report"}'},
            {"type": "function_call_output", "call_id": "c1", "output": "Found"},
            {"type": "custom_tool_call", "namespace": NAMESPACE, "name": CUSTOM,
             "call_id": "c2", "input": "SELECT 1"},
            {"type": "custom_tool_call_output", "call_id": "c2", "output": "1"},
        ],
        "tool_choice": {"type": "function", "namespace": NAMESPACE, "name": FUNCTION},
    }


class ToolAliasTests(unittest.TestCase):
    def test_long_function_and_custom_names_match_definitions_history_and_choice(self) -> None:
        body = request_body()
        before = copy.deepcopy(body)
        converted = responses_to_chat(body)
        aliases = [tool["function"]["name"] for tool in converted["tools"]]
        self.assertEqual(len(set(aliases)), 2)
        for alias in aliases:
            self.assertRegex(alias, r"^[A-Za-z0-9_-]{1,64}$")
        self.assertEqual(tool_name_map(body), {
            aliases[0]: {"type": "function", "namespace": NAMESPACE, "name": FUNCTION},
            aliases[1]: {"type": "custom", "namespace": NAMESPACE, "name": CUSTOM},
        })
        calls = [call for message in converted["messages"] for call in message.get("tool_calls", [])]
        self.assertEqual([call["function"]["name"] for call in calls], aliases)
        self.assertEqual(json.loads(calls[1]["function"]["arguments"]), {"input": "SELECT 1"})
        self.assertEqual(converted["tool_choice"]["function"]["name"], aliases[0])
        self.assertEqual(custom_tool_names(body), {aliases[1]})
        self.assertIn("Remote connector", converted["tools"][0]["function"]["description"])
        self.assertEqual(body, before)

    def test_aliases_are_stable_across_requests_and_tool_order(self) -> None:
        body = request_body()
        reordered = copy.deepcopy(body)
        reordered["tools"][0]["tools"].reverse()
        self.assertEqual(tool_name_map(body), tool_name_map(copy.deepcopy(body)))
        self.assertEqual(tool_name_map(body), tool_name_map(reordered))

    def test_ambiguous_long_namespace_boundaries_have_distinct_aliases(self) -> None:
        prefix = "mcp_apps_codex_" + "x" * 26
        name = "retrieve_remote_document_metadata"
        self.assertEqual(prefix + "__nested__" + name, prefix + "__" + "nested__" + name)
        body = {"model": "m", "input": "Hi", "tools": [
            {"type": "namespace", "name": prefix + "__nested", "tools": [
                {"type": "function", "name": name},
            ]},
            {"type": "namespace", "name": prefix, "tools": [
                {"type": "function", "name": "nested__" + name},
            ]},
        ]}
        names = tool_name_map(body)
        self.assertEqual(len(names), 2)
        self.assertEqual({entry["namespace"] for entry in names.values()}, {prefix, prefix + "__nested"})
        self.assertTrue(all(len(alias) <= 64 for alias in names))

    def test_short_names_preserve_spelling_and_65_character_names_are_aliased(self) -> None:
        name = "f" * 32
        namespace = "n" * 30
        body = {"model": "m", "input": "Hi", "tools": [
            {"type": "namespace", "name": namespace, "tools": [{"type": "function", "name": name}]},
        ]}
        self.assertEqual(list(tool_name_map(body)), [namespace + "__" + name])
        body["tools"][0]["name"] += "n"
        alias, entry = next(iter(tool_name_map(body).items()))
        self.assertLessEqual(len(alias), 64)
        self.assertNotEqual(alias, body["tools"][0]["name"] + "__" + name)
        self.assertEqual(entry["namespace"], namespace + "n")

    def test_generated_alias_cannot_shadow_a_literal_tool(self) -> None:
        body = request_body()
        alias = next(iter(tool_name_map(body)))
        body["tools"].insert(0, {"type": "function", "name": alias})
        with self.assertRaisesRegex(ConversionError, "collision"):
            responses_to_chat(body)

    def test_nonstreaming_response_restores_function_and_custom_tool_identity(self) -> None:
        body = request_body()
        aliases = [tool["function"]["name"] for tool in responses_to_chat(body)["tools"]]
        document = {"choices": [{"message": {"content": None, "tool_calls": [
            {"id": "next1", "type": "function", "function": {"name": aliases[0], "arguments": '{"query":"report"}'}},
            {"id": "next2", "type": "function", "function": {"name": aliases[1], "arguments": '{"input":"SELECT 1"}'}},
        ]}, "finish_reason": "tool_calls"}]}
        response = response_from_chat(document, body)
        function, custom = response["output"]
        self.assertEqual((function["type"], function["namespace"], function["name"]), ("function_call", NAMESPACE, FUNCTION))
        self.assertEqual((custom["type"], custom["namespace"], custom["name"]), ("custom_tool_call", NAMESPACE, CUSTOM))
        self.assertEqual(function["call_id"], "next1")
        self.assertEqual(function["arguments"], '{"query":"report"}')
        self.assertEqual(custom["call_id"], "next2")
        self.assertEqual(custom["input"], "SELECT 1")


class StreamingAliasTests(unittest.IsolatedAsyncioTestCase):
    async def test_fragmented_stream_restores_namespaces_and_tool_inputs(self) -> None:
        body = request_body()
        aliases = [tool["function"]["name"] for tool in responses_to_chat(body)["tools"]]
        chunks = [
            {"choices": [{"delta": {"tool_calls": [
                {"index": 0, "id": "next1", "function": {"name": aliases[0][:20], "arguments": '{"query":'}},
                {"index": 1, "id": "next2", "function": {"name": aliases[1][:20], "arguments": '{"input":"'}},
            ]}}]},
            {"choices": [{"delta": {"tool_calls": [
                {"index": 0, "function": {"name": aliases[0][20:], "arguments": '"report"}'}},
                {"index": 1, "function": {"name": aliases[1][20:], "arguments": '状态"}'}},
            ]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ]
        wire = b"".join(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode() for chunk in chunks)
        wire += b"data: [DONE]\n\n"

        class Content:
            async def iter_any(self):
                for position in range(0, len(wire), 7):
                    yield wire[position:position + 7]

        events = []
        async for frame in stream_from_chat(Content(), body):
            events.append(json.loads(frame.decode().split("data: ", 1)[1]))
        self.assertNotIn("response.failed", [event["type"] for event in events])
        completed = events[-1]
        self.assertEqual(completed["type"], "response.completed")
        function, custom = completed["response"]["output"]
        self.assertEqual((function["namespace"], function["name"]), (NAMESPACE, FUNCTION))
        self.assertEqual((custom["namespace"], custom["name"]), (NAMESPACE, CUSTOM))
        self.assertEqual(function["arguments"], '{"query":"report"}')
        self.assertEqual(custom["input"], "状态")
        for event in events:
            if event["type"] in ("response.output_item.added", "response.output_item.done"):
                self.assertEqual(event["item"]["namespace"], NAMESPACE)
                self.assertIn(event["item"]["name"], (FUNCTION, CUSTOM))


if __name__ == "__main__":
    unittest.main()
