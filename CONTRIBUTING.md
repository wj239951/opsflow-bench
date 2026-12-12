# Contributing to OpsFlow-Bench

感谢关注 OpsFlow-Bench！本项目遵循 **Apache-2.0** 协议，欢迎围绕「生产与运行优化」的 `Workspace2Dataset` 与 `Workspace2Bench` 贡献任务包、验证器、求解器或 DataFlow 算子。

## 本地开发环境

```bash
python -m venv .venv
# Windows
.\.venv\Scripts\pip install -e ".[dev]"
# Linux / macOS
.venv/bin/pip install -e ".[dev]"

pytest -v
```

## 提交任务包（Task Bundle）规范

1. **来源与授权清晰**：所有新增原始工作空间必须在 `task_spec.json` / `suite_manifest.json` 中注明来源、开源许可证及脱敏说明，禁止包含未授权的企业内部图纸或敏感数据。
2. **可重置与可复现**：通过 `opsflow pack --compute-ref` 生成任务包，并通过 `opsflow replay` 确认干净环境回放与 SHA256 一致。
3. **评分校准必过**：新增任务包或修改验证器后，必须通过 `opsflow calibrate` 全部 6 类样本校验（正解、合理替代解、隐蔽违约、报告虚报、缺工序、缺输入材料）。
4. **同源防泄漏分组**：同一工厂/同一源工程衍生出的多个任务必须归入同一个 `source_group`，不能跨 `train` / `test` 切分。

## 提交信息约定

遵循 Conventional Commits：`feat:`、`fix:`、`docs:`、`test:`、`chore:`。提交 PR 前请确保 `pytest -v` 与 GitHub Actions CI 全绿。
