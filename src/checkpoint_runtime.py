"""持久化检查点运行时 (Durable Checkpoint Runtime).

参考 cayu (durable runtime for long-horizon agents) 与 hi harness (长期跟进/主动工作)
的思想，用纯标准库实现功能聚焦版本：把一个长任务拆成多个幂等步骤，每步执行后
写检查点；进程中断后从最近检查点恢复，跳过已完成步骤，避免重复副作用。

设计目标：
- Step 是一个函数 step(state) -> new_state，带唯一 name（幂等键）。
- CheckpointStore 用 JSON 文件持久化检查点（含已完成步骤、状态快照、时间戳）。
- DurableRuntime.run() 遇到异常会保留检查点，可 resume() 续跑。
- 支持重试预算、步骤级日志、恢复后状态校验。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Callable, Dict, List, Optional


class RuntimeError_(Exception):
    """运行时错误（避免与内置 RuntimeError 混淆）。"""


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

StepFn = Callable[[Dict[str, object]], Dict[str, object]]


@dataclass
class Step:
    """一个可幂等执行的步骤。"""

    name: str
    fn: StepFn
    max_retries: int = 2

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("step name 不能为空")
        if self.max_retries < 0:
            raise ValueError("max_retries 不能为负")


@dataclass
class StepLog:
    """步骤执行日志。"""

    step_name: str
    status: str        # ok / retry / failed / skipped
    attempt: int
    ts: float
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Checkpoint:
    """检查点：已完成步骤 + 当前状态 + 游标。"""

    run_id: str
    completed: List[str] = field(default_factory=list)
    state: Dict[str, object] = field(default_factory=dict)
    cursor: int = 0
    updated: float = field(default_factory=time.time)
    logs: List[StepLog] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["logs"] = [log.to_dict() for log in self.logs]
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "Checkpoint":
        obj = cls(
            run_id=data["run_id"],
            completed=data.get("completed", []),
            state=data.get("state", {}),
            cursor=data.get("cursor", 0),
            updated=data.get("updated", time.time()),
        )
        obj.logs = [StepLog(**l) for l in data.get("logs", [])]
        return obj

    def digest(self) -> str:
        """状态摘要，用于恢复后校验一致性。"""
        payload = json.dumps(self.state, sort_keys=True, ensure_ascii=False)
        return hashlib.md5(payload.encode("utf-8")).hexdigest()[:10]


# ---------------------------------------------------------------------------
# 检查点存储
# ---------------------------------------------------------------------------

class CheckpointStore:
    """把检查点持久化到 JSON 文件。"""

    def __init__(self, path: str) -> None:
        self.path = Path(path)

    def exists(self) -> bool:
        return self.path.exists()

    def save(self, cp: Checkpoint) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(cp.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    def load(self) -> Checkpoint:
        if not self.exists():
            raise RuntimeError_("检查点文件不存在")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return Checkpoint.from_dict(data)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 核心：持久化运行时
# ---------------------------------------------------------------------------

class DurableRuntime:
    """长任务持久化运行时。"""

    def __init__(self, run_id: str, steps: List[Step], store: CheckpointStore) -> None:
        if not steps:
            raise RuntimeError_("至少需要一个步骤")
        self.run_id = run_id
        self.steps = steps
        self.store = store
        self.cp = Checkpoint(run_id=run_id)
        self._validate_unique_names()

    def _validate_unique_names(self) -> None:
        names = [s.name for s in self.steps]
        if len(names) != len(set(names)):
            raise RuntimeError_("步骤名必须唯一（幂等键）")

    def _log(self, step: str, status: str, attempt: int, detail: str = "") -> None:
        self.cp.logs.append(StepLog(step, status, attempt, time.time(), detail))

    def run(self, initial_state: Optional[Dict[str, object]] = None,
            fail_at: Optional[str] = None) -> Checkpoint:
        """执行任务。fail_at 可模拟在某步骤失败（用于演示恢复）。"""
        if self.store.exists():
            self.cp = self.store.load()
        else:
            self.cp = Checkpoint(run_id=self.run_id, state=dict(initial_state or {}))

        while self.cp.cursor < len(self.steps):
            step = self.steps[self.cp.cursor]
            if step.name in self.cp.completed:
                self._log(step.name, "skipped", 0, "恢复时跳过")
                self.cp.cursor += 1
                self.store.save(self.cp)
                continue

            if fail_at == step.name:
                self._log(step.name, "failed", 1, "模拟中断")
                self.store.save(self.cp)
                raise RuntimeError_(f"步骤 {step.name} 模拟中断，检查点已保存")

            success = False
            for attempt in range(1, step.max_retries + 2):
                try:
                    new_state = step.fn(dict(self.cp.state))
                    self.cp.state = new_state
                    self.cp.completed.append(step.name)
                    self._log(step.name, "ok", attempt)
                    success = True
                    break
                except Exception as e:
                    self._log(step.name, "retry", attempt, str(e))
            if not success:
                self.store.save(self.cp)
                raise RuntimeError_(f"步骤 {step.name} 重试耗尽")
            self.cp.cursor += 1
            self.cp.updated = time.time()
            self.store.save(self.cp)
        return self.cp

    def resume(self) -> Checkpoint:
        """从最近检查点续跑：重置游标从头遍历，已完成的步骤按幂等键跳过。"""
        self.cp = self.store.load()
        self.cp.cursor = 0
        self.store.save(self.cp)
        return self.run()

    def status(self) -> dict:
        return {
            "run_id": self.run_id,
            "cursor": self.cp.cursor,
            "total": len(self.steps),
            "completed": len(self.cp.completed),
            "digest": self.cp.digest(),
            "logs": len(self.cp.logs),
        }

    def verify_state(self, expected_digest: str) -> bool:
        """恢复后用摘要校验状态一致性。"""
        return self.cp.digest() == expected_digest


# ---------------------------------------------------------------------------
# 指标与检查点链
# ---------------------------------------------------------------------------

@dataclass
class StepMetric:
    """单个步骤的累计执行指标。"""

    step_name: str
    calls: int = 0
    retries: int = 0
    total_latency_ms: float = 0.0

    def avg_latency(self) -> float:
        return round(self.total_latency_ms / self.calls, 3) if self.calls else 0.0


class MetricsCollector:
    """从检查点日志汇总步骤级指标。"""

    def collect(self, cp: Checkpoint) -> Dict[str, StepMetric]:
        metrics: Dict[str, StepMetric] = {}
        for log in cp.logs:
            m = metrics.setdefault(log.step_name, StepMetric(log.step_name))
            if log.status == "ok":
                m.calls += 1
            elif log.status == "retry":
                m.retries += 1
        return metrics

    def summary(self, cp: Checkpoint) -> dict:
        metrics = self.collect(cp)
        return {
            "steps": len(metrics),
            "total_retries": sum(m.retries for m in metrics.values()),
            "total_calls": sum(m.calls for m in metrics.values()),
            "per_step": {k: m.avg_latency() for k, m in metrics.items()},
        }


class CheckpointChain:
    """检查点历史链：每次保存前留一份快照，支持回滚到任意历史版本。"""

    def __init__(self, directory: str, run_id: str) -> None:
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.versions: List[Path] = []

    def _path(self, idx: int) -> Path:
        return self.dir / f"{self.run_id}-{idx:03d}.json"

    def append(self, cp: Checkpoint) -> None:
        idx = len(self.versions)
        path = self._path(idx)
        path.write_text(
            json.dumps(cp.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        self.versions.append(path)

    def restore(self, idx: int) -> Checkpoint:
        if idx < 0 or idx >= len(self.versions):
            raise RuntimeError_(f"版本索引越界: {idx}")
        return Checkpoint.from_dict(
            json.loads(self.versions[idx].read_text(encoding="utf-8")))

    def latest(self) -> Optional[Checkpoint]:
        return self.restore(len(self.versions) - 1) if self.versions else None


# ---------------------------------------------------------------------------
# Demo
# ---------------------------------------------------------------------------

def build_demo_steps() -> List[Step]:
    def fetch(s):
        s["fetched"] = ["a", "b", "c"]
        return s

    def transform(s):
        s["transformed"] = [x.upper() for x in s.get("fetched", [])]
        return s

    def save_result(s):
        s["saved"] = True
        s["count"] = len(s.get("transformed", []))
        return s

    return [
        Step("fetch", fetch),
        Step("transform", transform),
        Step("save_result", save_result),
    ]


def demo() -> None:
    import tempfile
    print("=== 持久化检查点运行时 · 真实运行 ===")
    with tempfile.TemporaryDirectory() as d:
        store = CheckpointStore(str(Path(d) / "cp.json"))
        rt = DurableRuntime("run-001", build_demo_steps(), store)

        print("\n[1] 正常执行:")
        cp = rt.run({"origin": "demo"})
        print(f"    状态: {cp.state}")
        print(f"    已完成: {cp.completed}")
        print(f"    状态摘要: {cp.digest()}")
        print(f"    status: {rt.status()}")

        print("\n[2] 一致性校验:")
        print(f"    摘要匹配: {rt.verify_state(cp.digest())}")
        print(f"    错误摘要匹配: {rt.verify_state('deadbeef')}")

        print("\n[3] 中断恢复演示:")
        store.clear()
        rt2 = DurableRuntime("run-002", build_demo_steps(), store)
        try:
            rt2.run({"origin": "demo"}, fail_at="transform")
        except RuntimeError_ as e:
            print(f"    捕获中断: {e}")
        saved = store.load()
        print(f"    中断时已完成: {saved.completed} cursor={saved.cursor}")
        print(f"    中断时状态: {saved.state}")

        print("\n[4] 续跑（应跳过已完成步骤）:")
        rt3 = DurableRuntime("run-002", build_demo_steps(), store)
        cp3 = rt3.resume()
        print(f"    续跑后状态: {cp3.state}")
        skipped = [l.detail for l in cp3.logs if l.status == "skipped"]
        print(f"    跳过记录数: {len(skipped)} {skipped}")
        print(f"    最终已完成: {cp3.completed}")

        print("\n[5] 幂等验证（重复 run 不产生重复步骤）:")
        print(f"    completed 去重后长度: {len(set(cp3.completed))}/{len(cp3.completed)}")

        print("\n[6] 重试预算:")
        def flaky(s):
            flaky.calls += 1
            if flaky.calls < 3:
                raise ValueError("transient")
            s["ok"] = True
            return s
        flaky.calls = 0
        store.clear()
        rt4 = DurableRuntime("run-003", [Step("flaky", flaky, max_retries=3)], store)
        rt4.run({})
        print(f"    实际调用次数: {flaky.calls} (第3次成功)")
        print(f"    重试日志: {[l.status for l in rt4.cp.logs]}")

        print("\n[7] 步骤指标:")
        mc = MetricsCollector()
        print(f"    summary: {mc.summary(rt4.cp)}")

        print("\n[8] 检查点链回滚:")
        chain = CheckpointChain(str(Path(d) / "chain"), "run-chain")
        c1 = Checkpoint("run-chain", state={"v": 1})
        c2 = Checkpoint("run-chain", state={"v": 2}, completed=["s1"])
        chain.append(c1); chain.append(c2)
        print(f"    版本数: {len(chain.versions)}")
        print(f"    最新版本状态: {chain.latest().state}")
        print(f"    回滚 v0 状态: {chain.restore(0).state}")


if __name__ == "__main__":
    demo()
