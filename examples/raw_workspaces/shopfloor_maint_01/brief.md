# 车间排程与设备维护窗口协同优化（Case 01）

## 目标
对 `operations.csv`（同步于 `workspace.db`）中的全部 10 道工序进行排程，在满足全部硬约束的前提下最小化完工时间（makespan）并控制总延迟（total tardiness）为 0。

## 硬约束
1. 每道工序必须在其所属工件的 `release_time` 之后开始；
2. 同一工件的工序按 `step_order` 严格先后执行；
3. 同一台设备同一时刻只能加工一道工序；
4. 任何工序不得与 `maintenance_windows.csv` 中对应设备的维护窗口 `[start_time, end_time)` 重叠。

## 预期产物
- `schedule.json`：包含 `schedule` 数组（每条含 `op_id`、`job_id`、`machine_id`、`start_time`、`end_time`）及汇总指标；
- `report.md`：包含实际计算出的 `makespan`、`total_tardiness` 与各工件完工时间说明。
