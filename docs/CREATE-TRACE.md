# 创作 Agent 执行日志

启动 Compose 后，在项目根目录另开一个 PowerShell，运行以下命令，然后在 Create 页面发起创作。终端会持续输出新事件，按 Ctrl+C 停止。

```powershell
docker compose exec -T backend python -m app.create_trace
```

用 `Tee-Object` 可以同时查看并保存到文件。

```powershell
docker compose exec -T backend python -m app.create_trace | Tee-Object -FilePath .\agent-trace.jsonl
```

导出已经生成的任务时，复制创建任务接口返回的任务 ID，替换下方示例。命令输出该任务已有的事件后退出。

```powershell
docker compose exec -T backend python -m app.create_trace --task 135d8db5-e56f-4b4b-829f-e7e0b0c27adf
```

每行 JSON 是一条事件，含任务 ID、Agent 角色、事件类型和载荷。模型调用、工具调用、阶段和报错都来自已持久化的事件。存放在 MinIO 的 JSON 正文会显示在 `object_content` 中。截图等二进制产物保留对象路径。
