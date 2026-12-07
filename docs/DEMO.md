# 五分钟现场演示

在仓库根目录打开 PowerShell，按 [README](../README.md#安装与启动) 创建虚拟环境并安装开发依赖。

| 时间 | 操作和讲解 |
| --- | --- |
| 0:00–0:45 | 运行下方的演示命令。首行显示服务已经在临时端口启动。说明请求只能选择预置项目和任务类型，任务创建后由工作线程异步执行。 |
| 0:45–1:45 | 看 `succeeded` 和 `failed` 两段输出。对比退出码、stdout、stderr 和测试报告里的成功标志。报告由接口下载，失败任务的报告也可查看。 |
| 1:45–2:45 | 看脚本读取慢任务的实时日志，然后取消任务。对比 `cancelled` 与超时任务的 `timeout`。打开下面链接指向的执行器代码，说明何时释放进程树和清理工作目录。 |
| 2:45–4:00 | 打开 [AI_USAGE.md](AI_USAGE.md)，说明 Codex 编写了哪些部分。用下面的聚焦测试命令展示如何验证两个风险点：大输出会截断且进程仍能结束，正常完成、取消和超时后后代进程均会停止。 |
| 4:00–5:00 | 解释 SQLite 重启策略及其取舍。中断的任务记为失败，已完成任务的报告保留。补充预置项目的信任边界，以及 Windows 已验证、Linux 待验证的范围。 |

```powershell
.\.venv\Scripts\python.exe -m scripts.demo
.\.venv\Scripts\python.exe -m pytest -q -k 'descendant_process or log_caps'
```

讲到进程清理时，打开 [进程管理](../task_runner/process.py) 和 [执行器](../task_runner/service.py)。讲到 AI 验证时，以现场运行的测试结果和 [已有验证记录](AI_USAGE.md#验证方式) 为准。
