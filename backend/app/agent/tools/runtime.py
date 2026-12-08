import json
import os
import re
import signal
import subprocess
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


LOCAL_TIMEOUT = 10
REMOTE_TIMEOUT = 180
FAILURE_LIMIT = 3
COOLDOWN = 30
RESULT_LIMIT = 12_000
TEST_FALLBACK = "测试环境当前不可用，请跳过自动测试。请自行严格检查代码语法"
TRANSIENT = {"timeout", "unavailable", "execution_error", "invalid_result"}


class ToolError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code

    def as_dict(self) -> dict:
        return {"code": self.code, "message": str(self)}


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ReadFile(Arguments):
    path: str = Field(pattern=r"^(index\.html|results/[a-f0-9]{64}\.(json|txt))$")
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=6000, ge=1, le=6000)


class WriteFile(Arguments):
    path: Literal["index.html"]
    content: str = Field(min_length=1, max_length=768_000)


class EditFile(Arguments):
    filename: Literal["index.html"]
    target_content: str = Field(min_length=1, max_length=768_000)
    replacement_content: str = Field(max_length=768_000)


class ReadArtifact(Arguments):
    key: str = Field(pattern=r"^(trace/[a-f0-9-]{36}/[a-z0-9-]+-index\.html|created-[a-f0-9-]+/(v[0-9]+/[a-f0-9-]+/)?index\.html)$")


class Step(Arguments):
    action: Literal["click", "press", "expect_text"]
    target: str = Field(min_length=1, max_length=160)
    text: str = Field(default="", max_length=160)

    @model_validator(mode="after")
    def validate_target(self):
        if self.action == "press":
            if not re.fullmatch(r"[A-Za-z0-9 +_-]{1,40}", self.target):
                raise ValueError("测试按键格式无效")
        elif not re.fullmatch(r"#[A-Za-z_][A-Za-z0-9_-]*", self.target):
            raise ValueError("测试目标须为 CSS ID")
        return self


class BrowserTest(Arguments):
    html: str = Field(min_length=1, max_length=768_000)
    steps: list[Step] = Field(min_length=1, max_length=5)


class ModelRequest(Arguments):
    messages: list[dict] = Field(min_length=1)
    max_tokens: int = Field(ge=1, le=24_000)
    tools: list[dict] = Field(default_factory=list)


class SavePreview(Arguments):
    path: Literal["index.html"]
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=500)
    attempt: int = Field(ge=0, le=3)


@dataclass(frozen=True)
class Tool:
    arguments: type[Arguments]
    roles: frozenset[str]
    timeout: int
    breaker: str | None = None
    description: str = ""


ACTORS = frozenset({"planner", "coder", "tester", "reviewer"})
REGISTRY = {
    "read_file": Tool(ReadFile, ACTORS, LOCAL_TIMEOUT, description="读取本任务的临时结果文件，按字符 offset 和 limit 分页。"),
    "edit_file": Tool(EditFile, frozenset({"coder"}), LOCAL_TIMEOUT,
                      description="在 index.html 中精确替换唯一匹配的文本。保留原始空白，匹配多处时请扩大旧代码片段。"),
    "write_file": Tool(WriteFile, frozenset({"coder", "system"}), LOCAL_TIMEOUT),
    "read_artifact": Tool(ReadArtifact, frozenset({"coder", "tester", "reviewer", "system"}), REMOTE_TIMEOUT, "read_artifact"),
    "playwright": Tool(BrowserTest, frozenset({"tester"}), REMOTE_TIMEOUT, "playwright"),
    "model": Tool(ModelRequest, ACTORS, REMOTE_TIMEOUT, "deepseek"),
    "save_preview": Tool(SavePreview, frozenset({"system"}), REMOTE_TIMEOUT, "save_preview"),
}


@dataclass
class Circuit:
    failures: int = 0
    open_until: float = 0
    probing: bool = False
    epoch: int = 0


_circuits: dict[str, Circuit] = {}
_lock = Lock()


def enter_circuit(name: str) -> int:
    with _lock:
        circuit = _circuits.setdefault(name, Circuit())
        if circuit.open_until:
            if circuit.probing or monotonic() < circuit.open_until:
                raise ToolError("circuit_open", "该工具暂时不可用，请使用兜底逻辑。")
            circuit.probing = True
        return circuit.epoch


def finish_circuit(name: str, ticket: int, outcome: bool | None) -> None:
    with _lock:
        circuit = _circuits[name]
        if ticket != circuit.epoch:
            return
        if outcome is True:
            circuit.failures = 0
            if circuit.probing:
                circuit.epoch += 1
                circuit.open_until = 0
        elif outcome is False:
            circuit.failures += 1
            if circuit.probing or circuit.failures >= FAILURE_LIMIT:
                circuit.open_until = monotonic() + COOLDOWN
                circuit.epoch += 1
        circuit.probing = False


def task_path(directory: Path, value: str) -> Path:
    root = directory.resolve()
    path = (root / value).resolve()
    if not path.is_relative_to(root):
        raise ToolError("illegal_operation", "文件路径超出当前任务目录。")
    return path


def execute(name: str, arguments: dict, directory: Path, task_id: str, timeout: int):
    payload = json.dumps({"name": name, "arguments": arguments, "directory": str(directory), "task_id": task_id})
    with subprocess.Popen(
        [sys.executable, "-m", "app.agent.tools.worker"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", start_new_session=os.name == "posix",
    ) as process:
        try:
            output, _ = process.communicate(payload, timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            process.communicate()
            raise ToolError("timeout", f"工具执行超过 {timeout} 秒，已中断。") from None
    if process.returncode:
        raise ToolError("execution_error", "工具进程异常退出。")
    result = json.loads(output)
    if "error" in result:
        raise ToolError(**result["error"])
    return result["value"]


class ToolRuntime:
    def __init__(self, task_id: str, directory: Path) -> None:
        self.task_id = task_id
        self.directory = directory

    def invoke(self, role: str, name: str, arguments: dict):
        tool = REGISTRY.get(name)
        if tool is None:
            raise ToolError("unavailable", "该工具未注册。")
        if role not in tool.roles:
            raise ToolError("forbidden", "当前角色无权调用该工具。")
        try:
            validated = tool.arguments.model_validate(arguments)
        except ValidationError as error:
            fields = [".".join(map(str, item["loc"])) or "arguments"
                      for item in error.errors(include_input=False, include_context=False)]
            raise ToolError("invalid_arguments", "工具参数无效：" + "、".join(fields)) from None
        ticket = enter_circuit(tool.breaker) if tool.breaker else None
        outcome = None
        try:
            value = execute(name, validated.model_dump(), self.directory, self.task_id, tool.timeout)
            outcome = True
            return value
        except ToolError as error:
            outcome = False if error.code in TRANSIENT else None
            raise
        except (OSError, ValueError, KeyError):
            outcome = False
            raise ToolError("execution_error", "工具执行失败，未取得有效结果。") from None
        finally:
            if tool.breaker:
                finish_circuit(tool.breaker, ticket, outcome)

    def context_result(self, value: object, summary: str) -> object:
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if len(text) <= RESULT_LIMIT:
            return value
        suffix = ".txt" if isinstance(value, str) else ".json"
        relative = "results/" + sha256(text.encode()).hexdigest() + suffix
        path = task_path(self.directory, relative)
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return {"path": relative, "summary": summary[:240]}

    def model_tools(self, role: str, *, edit: bool = False) -> list[dict]:
        names = ("read_file", "edit_file") if edit else ("read_file",)
        return [
            {"type": "function", "function": {
                "name": name, "description": REGISTRY[name].description,
                "parameters": REGISTRY[name].arguments.model_json_schema(),
            }}
            for name in names if role in REGISTRY[name].roles
        ]
