# Inai：自建 Agent Harness

参考《Harness Engineering Guide》4.7 和 OpenHarness，逐步实现自己的 Agent 运行时。

## 第一优先级：一切皆可被观测

一次 Agent 运行应当可以从头到尾追踪。沿着同一个会话 ID，可以看清每轮推理的结果、调用了哪个工具、工具的耗时和结果，以及运行如何结束。发生失败时，能定位到具体步骤并看到原因。

新增功能时，观测能力与功能一起实现和验证。验收时既要看最终输出，也要能从运行记录还原产生这个输出的过程。

## 当前进度（2026-12-14）

本地演示使用固定逻辑执行 Echo，无需 API Key。`--model` 支持真实模型发起工具调用、接收工具结果并继续回答，也可以配合 `--chat` 进行多轮对话。每次模型回复支持一个工具调用，同一任务可经过多轮调用。

```text
用户输入
  → 写入 SessionState 消息历史
  → 假模型提出 echo 工具调用请求
  → RuntimeEngine 从 ToolRegistry 查找并执行工具
  → 将工具结果写入消息历史
  → 再次调用假模型
  → 返回最终文本
```

### 已完成

- 消息模型：普通消息、工具调用消息、工具结果消息，以及序列化和反序列化。
- 会话状态：保存会话 ID、消息历史和累计推理轮数。连续调用 `run()` 时可传入同一个 `SessionState`。
- 工具接口与注册表：注册工具、查询工具、提供工具参数 Schema。
- 运行时循环：保存模型回复、执行工具、回写结果、继续推理；无工具调用时结束。
- 工具错误反馈：工具不存在、执行异常或返回失败时，转换成失败的工具结果消息。
- 调用关联：工具结果通过 `parent_id` 关联原工具调用消息。
- 轮数限制：`max_turns` 默认 10，耗尽后抛出异常，避免无限循环。
- 运行事件：同一会话共用 `session_id`，一次输入的事件共用 `run_id`。工具事件用 `call_id` 关联，结束事件记录结束原因。
- `EchoTool`：校验 `text` 必须为字符串，在文本末尾追加「啦啦啦」并记录执行耗时。
- 命令行入口与测试：已验证普通文本、空文本、非法参数、工具缺失和轮数限制。

### 主要文件

| 文件 | 职责 |
| --- | --- |
| `core/message.py` | 消息类型、工具调用与结果消息 |
| `core/agent.py` | Agent 配置、执行状态枚举 |
| `core/tool.py` | 工具接口、工具结果和 Schema 定义 |
| `core/event.py` | 运行事件类型和序列化格式 |
| `runtime/state.py` | `SessionState`，保存会话历史和推理轮数 |
| `runtime/engine.py` | 推理、工具执行和循环控制 |
| `runtime/__main__.py` | 单次运行和终端多轮对话入口 |
| `tools/registry.py` | 工具注册与查找 |
| `tools/echo.py` | 用于验证闭环的回声工具 |
| `tools/file_read.py` | 只读启动时授权的工作区文本文件 |
| `test/test_message.py` | 消息模型测试 |
| `test/test_runtime.py` | 模型协议与运行闭环测试 |
| `test/test_file_read.py` | 文件读取与路径边界测试 |

## 运行演示

在项目根目录 `H:\code2\inai` 执行：

```powershell
python -X utf8 -m runtime "你好，harness"
```

预期输出：

```text
收到工具结果：你好，harness啦啦啦
```

不传文本时默认使用“你好”。当前假模型第一次固定请求 `echo`，收到工具结果后返回文本；它还不会根据任务自主选择工具。

加上 `--events` 查看运行事件。每条事件以一行 JSON 写入标准错误，最终回复写到标准输出。事件记录消息 ID、工具状态、耗时和失败类型，用户输入、工具参数及输出正文留在会话消息中。`--model` 默认开启事件输出。

```powershell
python -X utf8 -m runtime --events "你好，harness"
```

### 真实模型调用 Echo

配置 `AGNES_API_KEY` 后执行：

```powershell
python -X utf8 -m runtime --model "调用 echo 工具，text 为 hello，只回复工具返回的内容。"
```

在同一个 `run_id` 下可看到两次推理和一次 Echo 执行，预期回复为 `hello啦啦啦`。

### 真实模型读取文件

用 `--workspace` 指定工作区，用 `--read-file` 授权其中一个相对路径。正文将作为工具结果发送给配置的模型服务。

```powershell
python -X utf8 -m runtime --model --workspace . --read-file README.md "调用 file_read 读取 README.md，用一句话总结。"
```

只读工具需要显式启用。它拒绝越界、链接重定向和敏感路径，只读取 UTF-8 文本，正文上限为 16 KiB，超限时标注截断。运行事件记录工具状态和错误类型，正文留在会话消息里。

### 持续对话

配置 `AGNES_API_KEY` 后启动真实模型对话。

```powershell
python -X utf8 -m runtime --model --chat
```

逐条输入消息，输入 `/exit` 退出。每轮请求带上之前成功的对话历史，失败时可以继续输入。会话历史保存在当前进程中。

Python 调用方可以用同一个状态连续调用已有引擎。

```python
from runtime.state import SessionState

session = SessionState()
await engine.run("我叫小林", state=session)
reply = await engine.run("我叫什么？", state=session)
```

## 验证

安装 `pytest` 后，执行以下命令运行离线测试：

```powershell
python -m pytest -q
```

测试覆盖工具往返的模型协议、文件读取边界、正常回复、工具失败、轮数耗尽、模型请求异常和多轮对话的历史传递。

## 下一步

1. 保存会话状态和工具调用检查点，验证中断后能恢复。

运行时在执行前调用工具的 `check_permissions()`。参数 Schema 描述输入，Echo 与文件工具各自在 `call()` 中校验实际参数。
