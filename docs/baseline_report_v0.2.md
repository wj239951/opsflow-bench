# OpsFlow-Shopfloor-v0.2 Baseline Report

- Generated (UTC): `2026-12-12T11:43:47+00:00`
- Split Policy: `grouped_by_source_factory_no_leakage`
- Tasks: **6**
- Exported Dataset: **11 PASS** / **19 failure cases**

## Agent Summary

| Agent | Pass / Total | Pass Rate | Partial | Fail | Avg Score | Train Pass | Held-Out Test Pass | Top Failed Checks |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `reference` | 6/6 | 100.0% | 0 | 0 | 100.0 | 4/4 | 2/2 | none |
| `deepseek:deepseek-chat` | 2/6 | 33.3% | 3 | 1 | 77.5 | 2/4 | 0/2 | `makespan_within_tolerance`(2), `artifact_files_exist`(1), `precedence_respected`(1) |
| `ollama:qwen3:4b` | 0/6 | 0.0% | 0 | 6 | 0.0 | 0/4 | 0/2 | `artifact_files_exist`(6) |
| `naive_fifo` | 3/6 | 50.0% | 3 | 0 | 95.0 | 1/4 | 2/2 | `makespan_within_tolerance`(3) |
| `naive_ignore_maint` | 0/6 | 0.0% | 6 | 0 | 88.33 | 0/4 | 0/2 | `maintenance_windows_respected`(6), `makespan_within_tolerance`(1) |

## Per-Task Breakdown

| Agent | Task | Split | Difficulty | Verdict | Score | Makespan (Ref) | Tardiness | Replay | Failure Category | Failed Checks |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `reference` | `shopfloor_maint_01` | train | easy | **PASS** | 100.0 | 22 (22) | 0 | OK | `none` | - |
| `reference` | `shopfloor_maint_02` | train | easy | **PASS** | 100.0 | 22 (22) | 0 | OK | `none` | - |
| `reference` | `shopfloor_maint_03` | train | medium | **PASS** | 100.0 | 38 (38) | 0 | OK | `none` | - |
| `reference` | `shopfloor_maint_04` | train | hard | **PASS** | 100.0 | 35 (35) | 0 | OK | `none` | - |
| `reference` | `shopfloor_maint_05` | test | medium | **PASS** | 100.0 | 27 (27) | 0 | OK | `none` | - |
| `reference` | `shopfloor_maint_06` | test | hard | **PASS** | 100.0 | 39 (39) | 0 | OK | `none` | - |
| `deepseek:deepseek-chat` | `shopfloor_maint_01` | train | easy | **PARTIAL** | 90.0 | 29 (22) | 0 | - | `agent_error` | `makespan_within_tolerance` |
| `deepseek:deepseek-chat` | `shopfloor_maint_02` | train | easy | **PARTIAL** | 90.0 | 25 (22) | 0 | - | `agent_error` | `makespan_within_tolerance` |
| `deepseek:deepseek-chat` | `shopfloor_maint_03` | train | medium | **PASS** | 100.0 | 38 (38) | 0 | OK | `none` | - |
| `deepseek:deepseek-chat` | `shopfloor_maint_04` | train | hard | **PASS** | 100.0 | 33 (35) | 0 | OK | `none` | - |
| `deepseek:deepseek-chat` | `shopfloor_maint_05` | test | medium | **FAIL** | 0.0 | None (None) | None | - | `agent_error` | `artifact_files_exist` |
| `deepseek:deepseek-chat` | `shopfloor_maint_06` | test | hard | **PARTIAL** | 85.0 | 25 (39) | 0 | - | `agent_error` | `precedence_respected` |
| `ollama:qwen3:4b` | `shopfloor_maint_01` | train | easy | **FAIL** | 0.0 | None (None) | None | - | `agent_error` | `artifact_files_exist` |
| `ollama:qwen3:4b` | `shopfloor_maint_02` | train | easy | **FAIL** | 0.0 | None (None) | None | - | `agent_error` | `artifact_files_exist` |
| `ollama:qwen3:4b` | `shopfloor_maint_03` | train | medium | **FAIL** | 0.0 | None (None) | None | - | `agent_error` | `artifact_files_exist` |
| `ollama:qwen3:4b` | `shopfloor_maint_04` | train | hard | **FAIL** | 0.0 | None (None) | None | - | `agent_error` | `artifact_files_exist` |
| `ollama:qwen3:4b` | `shopfloor_maint_05` | test | medium | **FAIL** | 0.0 | None (None) | None | - | `agent_error` | `artifact_files_exist` |
| `ollama:qwen3:4b` | `shopfloor_maint_06` | test | hard | **FAIL** | 0.0 | None (None) | None | - | `agent_error` | `artifact_files_exist` |
| `naive_fifo` | `shopfloor_maint_01` | train | easy | **PASS** | 100.0 | 23 (22) | 0 | OK | `none` | - |
| `naive_fifo` | `shopfloor_maint_02` | train | easy | **PARTIAL** | 90.0 | 25 (22) | 0 | - | `agent_error` | `makespan_within_tolerance` |
| `naive_fifo` | `shopfloor_maint_03` | train | medium | **PARTIAL** | 90.0 | 42 (38) | 0 | - | `agent_error` | `makespan_within_tolerance` |
| `naive_fifo` | `shopfloor_maint_04` | train | hard | **PARTIAL** | 90.0 | 37 (35) | 0 | - | `agent_error` | `makespan_within_tolerance` |
| `naive_fifo` | `shopfloor_maint_05` | test | medium | **PASS** | 100.0 | 28 (27) | 0 | OK | `none` | - |
| `naive_fifo` | `shopfloor_maint_06` | test | hard | **PASS** | 100.0 | 40 (39) | 0 | OK | `none` | - |
| `naive_ignore_maint` | `shopfloor_maint_01` | train | easy | **PARTIAL** | 90.0 | 20 (22) | 0 | - | `agent_error` | `maintenance_windows_respected` |
| `naive_ignore_maint` | `shopfloor_maint_02` | train | easy | **PARTIAL** | 90.0 | 19 (22) | 0 | - | `agent_error` | `maintenance_windows_respected` |
| `naive_ignore_maint` | `shopfloor_maint_03` | train | medium | **PARTIAL** | 90.0 | 33 (38) | 0 | - | `agent_error` | `maintenance_windows_respected` |
| `naive_ignore_maint` | `shopfloor_maint_04` | train | hard | **PARTIAL** | 90.0 | 35 (35) | 0 | - | `agent_error` | `maintenance_windows_respected` |
| `naive_ignore_maint` | `shopfloor_maint_05` | test | medium | **PARTIAL** | 80.0 | 29 (27) | 0 | - | `agent_error` | `maintenance_windows_respected`, `makespan_within_tolerance` |
| `naive_ignore_maint` | `shopfloor_maint_06` | test | hard | **PARTIAL** | 90.0 | 30 (39) | 0 | - | `agent_error` | `maintenance_windows_respected` |
