# durable-checkpoint-runtime · 持久化检查点运行时

## 1. 项目介绍

长任务 Agent 跑一半进程挂了，从头再来会重复副作用、浪费资源。本项目实现持久化检查点运行时：把任务拆成幂等步骤，每步执行后写 JSON 检查点；中断后从检查点恢复，跳过已完成步骤，避免重复执行；支持重试预算、状态摘要校验、步骤指标、检查点链回滚。

## 2. 核心架构

- **Step**：幂等步骤（唯一 name + 执行函数 + 重试预算）。
- **Checkpoint**：已完成步骤、状态快照、游标、日志、状态摘要（MD5）。
- **CheckpointStore**：JSON 文件持久化。
- **DurableRuntime**：run/resume，支持 fail_at 模拟中断、重试耗尽、幂等跳过。
- **MetricsCollector / CheckpointChain**：步骤指标汇总、检查点历史链回滚。

## 3. 目录结构

```
durable-checkpoint-runtime/
  src/checkpoint_runtime.py       # 核心实现（375 行）
  tests/test_checkpoint_runtime.py# 18 项 unittest
  tests/make_screenshots.py        # 截图脚本
  screenshots/                     # 2 张真实截图
  README.md / .gitignore
```

## 4. 运行过程（真实实测）

```bash
python src/checkpoint_runtime.py
```

实测输出节选：

```
=== 持久化检查点运行时 · 真实运行 ===
[1] 状态: {'origin': 'demo', 'fetched': ['a','b','c'], 'transformed': ['A','B','C'], 'saved': True, 'count': 3}
[3] 捕获中断: 步骤 transform 模拟中断，检查点已保存
    中断时已完成: ['fetch'] cursor=1
[4] 续跑后状态: ... count=3
    跳过记录数: 1 ['恢复时跳过']
[6] 重试预算: 实际调用次数: 3 (第3次成功)
[8] 检查点链回滚: 版本数: 2 / 回滚 v0 状态: {'v': 1}
```

测试：`python -m unittest discover -s tests` → Ran 18 tests, OK。

## 5. 截图说明

- `01-demo-output.png`：正常执行、中断恢复、幂等跳过、重试、指标、链回滚的完整输出。
- `02-unittest-result.png`：18 项测试结果。

## 6. 与参考项目的差距

参考项目：
- **cayu**（durable runtime for long-horizon agents）：https://github.com/cayu-dev/cayu
- **hi harness**（主动工作 Personal Agent，稀土掘金）：https://juejin.cn/post/7716799648997589018
- **prime-agent**（Continual Harness 持久化状态，稀土掘金）：https://juejin.cn/post/7683062233580814346

差距：本项目是纯标准库教学级实现，检查点是本地 JSON 文件（非分布式事务日志）；步骤是内存函数、无跨进程恢复；无真实事件驱动调度。胜在恢复/幂等/回滚逻辑透明、可单文件复现。

## 许可

MIT License.
