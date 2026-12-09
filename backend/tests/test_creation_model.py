import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from app.agent.models.deepseek import CreationModel, GenerationError, repository
from app.agent.tools.runtime import ToolError, ToolRuntime


def reply(content=""):
    return {"content": content, "tool_calls": []}


def tool_calls(*names):
    return {"content": "", "tool_calls": [
        {"id": f"call-{index}", "function": {"name": name, "arguments": "{}"}}
        for index, name in enumerate(names)
    ]}


class CreationModelTests(TestCase):
    def setUp(self):
        self.events = {}
        self.model_inputs = []
        self.runtime = Mock(spec=ToolRuntime)
        self.runtime.model_tools.return_value = [
            {"function": {"name": name}} for name in ("read_file", "edit_file")
        ]
        self.runtime.context_result.side_effect = lambda value, summary: value
        self.responses = iter(())
        self.tool_results = iter(())
        self.runtime.invoke.side_effect = self.invoke
        self.model = CreationModel("task", "conversation", self.runtime)
        self.enterContext(patch.object(repository, "get_event", side_effect=lambda task, key: self.events.get(key)))
        self.enterContext(patch.object(
            repository, "append_event",
            side_effect=lambda task, key, actor, kind, payload: self.events.setdefault(key, deepcopy(payload)),
        ))

    def invoke(self, actor, name, arguments):
        if name == "model":
            self.model_inputs.append(deepcopy(arguments["messages"]))
            return next(self.responses)
        result = next(self.tool_results)
        if isinstance(result, ToolError):
            raise result
        return result

    def call(self, actor="planner", *, edit=False):
        return self.model.call(actor, "run", [{"role": "system", "content": "返回 JSON 对象"}], 4000,
                               allow_tools=True, edit=edit)

    def test_corrects_json_using_parser_feedback_and_caches_only_valid_result(self):
        self.responses = iter([reply('{"plan":'), reply("[]"), reply('{"plan":"ok"}')])
        self.assertEqual(self.call(), {"plan": "ok"})
        self.assertEqual(self.model_inputs[1][-2]["content"], '{"plan":')
        self.assertIn("第 1 行", self.model_inputs[1][-1]["content"])
        self.assertIn("顶层必须是对象", self.model_inputs[2][-1]["content"])
        self.assertEqual(self.call(), {"plan": "ok"})
        self.assertEqual(len(self.model_inputs), 3)

    def test_invalid_json_exhausts_two_retries(self):
        self.responses = iter([reply()] * 3)
        with self.assertRaisesRegex(GenerationError, "重试 2 次后仍未修正"):
            self.call()
        self.assertEqual(len(self.model_inputs), 3)
        self.assertNotIn("run:model:output", self.events)

    def test_recovers_a_legacy_invalid_checkpoint_output(self):
        self.events["run:model:output"] = {"content": "[]"}
        self.responses = iter([reply('{"plan":"ok"}')])
        self.assertEqual(self.call(), {"plan": "ok"})
        self.assertEqual(self.call(), {"plan": "ok"})
        self.assertEqual(len(self.model_inputs), 1)

    def test_successful_calls_are_unlimited_and_reset_failure_streak(self):
        failure = ToolError("invalid_arguments", "bad offset")
        self.responses = iter([tool_calls("read_file")] * 32 + [reply('{"done":true}')])
        self.tool_results = iter([failure, failure, {"page": 1}] * 4 + [{"page": 2}] * 20)
        self.assertEqual(self.call("coder"), {"done": True})
        self.assertEqual(len(self.model_inputs), 33)
        self.assertEqual(json.loads(self.model_inputs[1][-1]["content"])["error"]["message"], "bad offset")

    def test_three_consecutive_failures_stop_even_inside_a_tool_batch(self):
        self.responses = iter([tool_calls("read_file"), tool_calls("read_file", "read_file", "read_file")])
        self.tool_results = iter([ToolError("invalid_arguments", "bad offset")] * 3)
        with self.assertRaisesRegex(GenerationError, "连续 3 次工具调用失败"):
            self.call("coder")
        self.assertEqual(len(self.model_inputs), 2)
        self.assertNotIn("run-step-1:requested-tool:2:input", self.events)

    def test_json_retry_keeps_edit_result_without_calling_tool_again(self):
        with TemporaryDirectory() as folder:
            self.runtime.directory = Path(folder)
            (self.runtime.directory / "index.html").write_bytes(b"<html>edited</html>")
            self.responses = iter([tool_calls("edit_file"), reply("bad JSON"), reply('{"edited":true}')])
            self.tool_results = iter([{"replacements": 1}])
            with patch("app.agent.models.deepseek.save_artifact", return_value="artifact") as save_artifact:
                self.assertEqual(self.call("coder", edit=True), {"edit_object_key": "artifact"})
                save_artifact.assert_called_once()
            self.assertEqual(self.model_inputs[-1][-3]["role"], "tool")
