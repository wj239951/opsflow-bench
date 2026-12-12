# OpsFlow-Bench

[![CI](https://github.com/wj239951/opsflow-bench/actions/workflows/ci.yml/badge.svg)](https://github.com/wj239951/opsflow-bench/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)

面向「生产与运行优化」场景的 **Workspace2Dataset** 与 **Workspace2Bench** 开源工具（魔搭 AI 公开赛 2027 · 课题 8.1）。

- **GitHub 仓库**：https://github.com/wj239951/opsflow-bench
- **魔搭社区仓库**：待同步发布后补充互链（按赛事要求双向开源并互附链接）

将车间排程与设备维护窗口协同优化的原始工作空间转化为**可重置、带 SHA256 校验的任务包**，支持多步 Agent 工具调用录制、干净环境确定性回放、过程 + 结果双层约束核验，以及标准训练数据（SFT/RL JSONL）与评测基准导出。

## 目录结构

```text
opsflow-bench/
├── pyproject.toml
├── Dockerfile.sandbox                   # 断网/限时/非 root 的容器沙盒镜像（--sandbox docker）
├── LICENSE                              # Apache-2.0
├── examples/
│   ├── suite_manifest.json              # 6 题套件清单（按源厂区分组：factory_alpha train / factory_beta test）
│   ├── mcp_config.json                  # DataFlow-Harness / Coding Agent 挂载 MCP Server 配置示例
│   ├── pipelines/
│   │   └── dataflow_workspace2dataset.py # OpenDCAI DataFlow 风格端到端流水线示例
│   └── raw_workspaces/
│       ├── shopfloor_maint_01..04/      # 训练集（Easy / Medium / Hard：双维护窗瓶颈、急单插入）
│       └── shopfloor_maint_05..06/      # 留出测试集（EV 电池结构件产线、多班次底盘焊接线）
├── docs/
│   └── baseline_report_v0.2.md          # 6 题 × 5 组基线实测报告（含 DeepSeek 与本地 qwen3:4b）
├── src/opsflow_bench/
│   ├── schemas.py                       # TaskSpec / Trajectory / VerificationResult 数据结构
│   ├── packager.py                      # 原始工作空间 → 可重置任务包（含 SQLite 构建与 SHA256 清单）
│   ├── sandbox.py                       # 干净环境重置与初始状态校验
│   ├── docker_sandbox.py                # Docker 容器隔离执行后端（--network none / 资源限额）
│   ├── reference_solver.py              # 纯 Python 参考求解器（零外部依赖）
│   ├── verifier.py                      # 过程 + 结果双层确定性核验（区分 PASS / PARTIAL / FAIL）
│   ├── calibration.py                   # 6 类样本自动评分校准套件
│   ├── tools.py                         # 路径隔离沙盒工具（文件读写、只读 SQLite、Python 执行、约束自检）
│   ├── runner.py                        # 参考流程、OpenAI 兼容 / Ollama 原生 Agent 执行器与 Replay 回放器
│   ├── benchmark.py                     # 多任务/多基线批量评测、断点续跑与 Markdown 报告生成
│   ├── exporter.py                      # Workspace2Dataset / Workspace2Bench 导出
│   ├── dataflow_adapter/                # OpenDCAI DataFlow 算子兼容层（OperatorABC / Registry / Pipeline）
│   ├── mcp_server.py                    # 标准 JSON-RPC 2.0 MCP Stdio Server（6 个工具）
│   └── cli.py                           # opsflow 命令行入口
└── tests/
    ├── test_end_to_end.py               # 独立复现回放、换材料泛化、评分校准与 6 题套件测试
    └── test_v03_ecosystem.py            # DataFlow 算子流水线、MCP Stdio 子进程通信与 Docker 沙盒测试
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

### 6 题批量基线评测与评分校准

```powershell
# 运行 6 题套件（支持 --resume 断点续跑、deepseek:<model>、ollama:<model>）
.\.venv\Scripts\opsflow bench `
  --suite examples\suite_manifest.json `
  --out-dir runs\baseline_v0_2 `
  --agents reference deepseek:deepseek-chat ollama:qwen3:4b naive_fifo naive_ignore_maint `
  --resume

# 对任意任务包运行 6 类样本评分校准（正解 / 合理替代解 / 维护窗隐蔽冲突 / 报告虚报 / 漏工序 / 缺输入材料）
.\.venv\Scripts\opsflow calibrate --bundle runs\baseline_v0_2\bundles\shopfloor_maint_06 --workdir runs\cal_06
```

### OpenDCAI DataFlow 算子流水线、MCP Server 与 Docker 沙盒

```powershell
# 1. 运行 OpenDCAI DataFlow 风格流水线（干净回放校验 -> 过滤导出 SFT PASS 与失败分流）
.\.venv\Scripts\opsflow dataflow-run --bench-dir runs\baseline_v0_2 --out-dir runs\dataflow_v0_3

# 2. 启动标准 MCP Stdio Server（可按 examples/mcp_config.json 接入 DataFlow-Harness / Coding Agent）
.\.venv\Scripts\opsflow mcp

# 3. 可选：构建并使用 Docker 断网容器沙盒执行 Agent 求解脚本（需启动 Docker 守护进程）
docker build -f Dockerfile.sandbox -t opsflow-sandbox:0.3 .
.\.venv\Scripts\opsflow replay --bundle runs\baseline_v0_2\bundles\shopfloor_maint_01 --trajectory runs\baseline_v0_2\trajectories\reference\shopfloor_maint_01.json --workdir runs\replay_docker --sandbox docker
```

## 首批实测基线（6 题 × 5 组，v0.2）

完整逐题明细见 [docs/baseline_report_v0.2.md](docs/baseline_report_v0.2.md)（共采集 30 条轨迹：11 条通过干净环境确定性回放的 `PASS` 轨迹 + 19 条失败案例）：

| Agent | Pass / Total | Pass Rate | Partial | Fail | Avg Score | Train (4) | Held-Out Test (2) | 主要失败项 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `reference` | 6/6 | 100.0% | 0 | 0 | 100.0 | 4/4 | 2/2 | none |
| `deepseek:deepseek-chat` | 2/6 | 33.3% | 3 | 1 | 77.5 | 2/4 | 0/2 | `makespan_within_tolerance`(2), `artifact_files_exist`(1), `precedence_respected`(1) |
| `ollama:qwen3:4b` | 0/6 | 0.0% | 0 | 6 | 0.0 | 0/4 | 0/2 | `artifact_files_exist`(6)（读完文件后未写 `solve.py` 直接执行） |
| `naive_fifo` | 3/6 | 50.0% | 3 | 0 | 95.0 | 1/4 | 2/2 | `makespan_within_tolerance`(3) |
| `naive_ignore_maint` | 0/6 | 0.0% | 6 | 0 | 88.33 | 0/4 | 0/2 | `maintenance_windows_respected`(6) |

实测中的两个代表性现象：
- **合理替代解验证**：`deepseek-chat` 在 `shopfloor_maint_04` 上找到了 `makespan=33`（优于参考求解器的 `35`）且全部硬约束通过的合法解，验证器正确给出 `PASS (100.0)` 并通过独立回放；
- **隐蔽违约拦截**：`deepseek-chat` 在留出题 `shopfloor_maint_06` 上给出了看似极优的 `makespan=25`（参考 `39`）且避开了维护窗，验证器精准拦截到其中的 `precedence_respected` 违约，降级为 `PARTIAL (85.0)`。

## 双层验证与评分校准说明

`ShopfloorScheduleVerifier` 对每次执行做 4 层分项核验（总分 100）：
1. **产物与格式完整性（20 分，硬性）**：检查 `schedule.json` / `report.md` 存在性及工序全覆盖、工时/机台匹配。
2. **工程硬约束（50 分，硬性）**：工件释放时间（10）、同工件工序先后顺序（15）、单机不重叠（15）、设备维护窗口无冲突（10）。
3. **目标函数容差（20 分，允许合理替代解法）**：`makespan <= reference_makespan * max_makespan_ratio`（10）、`total_tardiness <= max_total_tardiness`（10）。
4. **过程与报告核验（10 分）**：`report.md` 数值与 `schedule.json` 实算指标一致（5）；轨迹中包含前置工具检查（5）。

失败按规范归类为 `material_missing`、`env_or_grader_error` 或 `agent_error`。

## 数据来源与开源协议

- **代码许可证**：[Apache-2.0](LICENSE)
- **当前示例数据**：`examples/raw_workspaces/shopfloor_maint_01..06` 为本项目独立构造的合成工业排程案例，按 `factory_alpha`（train）与 `factory_beta`（held-out test）分组隔离，不含任何未授权企业敏感数据，采用 Apache-2.0 协议开放使用。
- **贡献指南**：见 [CONTRIBUTING.md](CONTRIBUTING.md)。
