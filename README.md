# OpsFlow-Bench

面向「生产与运行优化」场景的 **Workspace2Dataset** 与 **Workspace2Bench** 开源工具原型（魔搭 AI 公开赛 2027 · 课题 8.1）。

将车间排程与设备维护窗口协同优化的原始工作空间转化为**可重置、带 SHA256 校验的任务包**，支持多步 Agent 工具调用录制、干净环境确定性回放、过程 + 结果双层约束核验，以及标准训练数据（SFT/RL JSONL）与评测基准导出。

## 目录结构

```text
opsflow-bench/
├── pyproject.toml
├── LICENSE                              # Apache-2.0
├── examples/raw_workspaces/
│   ├── shopfloor_maint_01/              # 3 机台 / 4 工件 / 10 工序 / 3 维护窗
│   └── shopfloor_maint_02/              # 4 机台 / 5 工件 / 12 工序 / 4 维护窗（同场景换材料样例）
├── src/opsflow_bench/
│   ├── schemas.py                       # TaskSpec / Trajectory / VerificationResult 数据结构
│   ├── packager.py                      # 原始工作空间 → 可重置任务包（含 SQLite 构建与 SHA256 清单）
│   ├── sandbox.py                       # 干净环境重置与初始状态校验
│   ├── reference_solver.py              # 纯 Python 参考求解器（零外部依赖）
│   ├── verifier.py                      # 过程 + 结果双层确定性核验（区分 PASS / PARTIAL / FAIL）
│   ├── tools.py                         # 路径隔离沙盒工具（文件读写、只读 SQLite、Python 执行、约束自检）
│   ├── runner.py                        # 参考流程执行器、OpenAI 兼容 Agent 执行器与 Replay 回放器
│   ├── exporter.py                      # Workspace2Dataset / Workspace2Bench 导出与 DataFlow 算子适配
│   └── cli.py                           # opsflow 命令行入口
└── tests/
    └── test_end_to_end.py               # 覆盖独立复现回放、换材料泛化、评分校准与导出的测试集
```

## 快速开始

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
.\.venv\Scripts\pytest -v
```

### 端到端 CLI 示例

```powershell
# 1. 打包原始工作空间为可重置任务包（自动计算参考基线与 SHA256 清单）
.\.venv\Scripts\opsflow pack `
  --raw-dir examples\raw_workspaces\shopfloor_maint_01 `
  --out-dir runs\bundles\case01 `
  --task-id shopfloor_maint_01 `
  --compute-ref

# 2. 在干净工作区运行参考流程并录制步级轨迹
.\.venv\Scripts\opsflow run `
  --bundle runs\bundles\case01 `
  --workdir runs\work\case01 `
  --mode reference `
  --trajectory-out runs\trajectories\case01_ref.json

# 3. 独立干净环境回放并复算分项核验结果
.\.venv\Scripts\opsflow replay `
  --bundle runs\bundles\case01 `
  --trajectory runs\trajectories\case01_ref.json `
  --workdir runs\replay\case01

# 4. 导出 Workspace2Dataset（SFT JSONL + 失败案例分流）与 Workspace2Bench 清单
.\.venv\Scripts\opsflow export dataset --inputs runs\trajectories\case01_ref.json --out exports\dataset
.\.venv\Scripts\opsflow export bench --inputs runs\bundles\case01 --out exports\bench\bench_manifest.json
```

### 接入真实 LLM Agent（OpenAI 兼容接口）

```powershell
.\.venv\Scripts\pip install -e ".[llm]"
$env:OPENAI_API_KEY = "sk-xxx"
$env:OPENAI_BASE_URL = "https://api.deepseek.com/v1"

.\.venv\Scripts\opsflow run `
  --bundle runs\bundles\case01 `
  --workdir runs\work\case01_llm `
  --mode llm `
  --model deepseek-chat `
  --trajectory-out runs\trajectories\case01_deepseek.json
```

## 双层验证与评分校准说明

`ShopfloorScheduleVerifier` 对每次执行做 4 层分项核验（总分 100）：
1. **产物与格式完整性（20 分，硬性）**：检查 `schedule.json` / `report.md` 存在性及工序全覆盖、工时/机台匹配。
2. **工程硬约束（50 分，硬性）**：工件释放时间（10）、同工件工序先后顺序（15）、单机不重叠（15）、设备维护窗口无冲突（10）。
3. **目标函数容差（20 分，允许合理替代解法）**：`makespan <= reference_makespan * max_makespan_ratio`（10）、`total_tardiness <= max_total_tardiness`（10）。
4. **过程与报告核验（10 分）**：`report.md` 数值与 `schedule.json` 实算指标一致（5）；轨迹中包含前置工具检查（5）。

失败按规范归类为 `material_missing`、`env_or_grader_error` 或 `agent_error`。
