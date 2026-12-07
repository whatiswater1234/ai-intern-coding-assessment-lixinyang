# AI 效能平台实习考察题：代码任务执行服务

本仓库是面向「AI 效能研发实习生」的考察题。候选人需要 fork 本仓库，在 3 天内实现一个可运行的小型服务，并在面试中演示与继续修改。

## 本实现的启动与验证

服务使用 Python、FastAPI 和 SQLite，支持预置 Python 项目的 `lint`、`test` 和 `build`。它默认在本地运行，同时处理两个任务，并保存任务状态、日志和产物。

### 安装与启动

需要 Python 3.11 或更新版本。以下命令在仓库根目录的 PowerShell 中运行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn task_runner.api:app --host 127.0.0.1 --port 8000
```

Linux 上使用 `.venv/bin/python`。只运行服务时可安装 `requirements.txt`。服务使用一个 Uvicorn 进程，默认将数据写入 `tmp/task-runner/`，可以通过环境变量 `TASK_RUNNER_DATA_DIR` 更改。接口文档在 [本机 Swagger UI](http://127.0.0.1:8000/docs)。

### 创建、查询和取消任务

在另一个 PowerShell 窗口运行以下命令。

```powershell
$base = 'http://127.0.0.1:8000'
$payload = @{ source_id = 'demo'; task_type = 'test'; timeout_seconds = 15 } | ConvertTo-Json
$task = Invoke-RestMethod -Method Post -Uri "$base/tasks" -ContentType 'application/json' -Body $payload
$url = "$base/tasks/$($task.id)"
Invoke-RestMethod -Uri $url
Invoke-RestMethod -Uri "$url/logs"
Invoke-RestMethod -Uri "$url/artifacts"
```

任务异步执行。等状态变为 `succeeded` 或 `failed` 后再次查询产物，测试报告可以通过响应中的 `download_url` 下载。用 `demo-fail` 可演示失败，用 `demo-slow` 可演示运行中日志、取消和超时。取消命令为 `Invoke-RestMethod -Method Post -Uri "$url/cancel"`。构建可提交 `demo` 的 `build` 任务，生成 `build.zip`。

### 自动化测试与演示

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m scripts.demo
```

演示脚本会在临时端口启动服务，演示成功、失败、日志和产物下载、运行中取消和超时，结束后关闭服务并删除演示数据。现场的操作、讲解和 AI 验证步骤见 [五分钟演示](docs/DEMO.md)。

### 使用边界

服务面向本机与受信任的预置项目。临时工作目录和进程清理提供任务间的文件组织和生命周期管理。任务运行权限与服务进程相同。

## 考察目标

我们希望评估候选人的以下能力：

- 理解需求并把模糊问题转化为可运行的工程实现
- 后端接口设计、状态管理与错误处理
- 进程、临时目录、日志等系统资源控制
- 基本的权限与安全设计
- 测试、复现与文档能力
- 是否能用 AI 工具提升效率，并验证 AI 生成结果

## 题目

请实现一个**代码任务执行服务**，用于在隔离的工作目录中执行代码检查、测试或构建任务，并支持查询任务状态、日志与产物。

### 基本功能

至少实现以下接口：

1. 创建任务

```
POST /tasks
```

请求包含：

- 代码来源，例如本地压缩包、预置仓库 ID 或指定目录
- 任务类型，例如 `lint`、`test`、`build`
- 可选的超时时间

2. 查询任务状态

```
GET /tasks/{id}
```

返回：

- 状态：`queued` / `running` / `succeeded` / `failed` / `timeout` / `cancelled`
- 开始与结束时间
- 退出码与错误信息

3. 查看任务日志

```
GET /tasks/{id}/logs
```

要求：

- 记录标准输出与错误输出
- 日志有大小上限
- 任务运行中也能读取已有日志

4. 取消任务

```
POST /tasks/{id}/cancel
```

5. 查询产物

```
GET /tasks/{id}/artifacts
```

任务完成后可返回测试报告、构建结果或压缩包。

### 安全与可靠性要求

- 只允许执行预先定义的任务类型，不允许直接执行任意 shell 字符串
- 每个任务必须有超时
- 日志不能无限增长
- 任务完成后必须清理临时文件和子进程
- 同一时间可并发执行多个任务
- 需要考虑重复取消、任务不存在、服务重启等情况

### 技术栈

可以使用 Rust、Python 或 Go 中任意一门语言。允许前端，但不是硬性要求。

### 允许使用 AI 工具

可以使用 AI 辅助编码，但需要在 `AI_USAGE.md` 中说明 AI 参与了哪些部分，以及你如何验证 AI 生成的结果。

## 提交要求

请提交到本仓库的 Pull Request，内容包括：

- 源代码
- `README.md`：启动、使用与验证方法
- `DESIGN.md`：设计方案、取舍与已知限制
- `AI_USAGE.md`：AI 使用说明
- 自动化测试
- 演示视频或现场演示脚本

详细提交指引见 [docs/SUBMISSION.md](docs/SUBMISSION.md)。

## 时间与投入

- 收到题目后 72 小时内完成
- 建议实际投入 4–8 小时
- 面试时现场运行项目，并完成一个追加需求

## 后续面试

通过初筛后，我们会安排约 60–90 分钟面试，包括：

1. 候选人现场运行并讲解自己的实现
2. 代码追问与方案讨论
3. 现场新增一个小需求，观察候选人如何继续修改
