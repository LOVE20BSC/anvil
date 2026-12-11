# Agent 指引

- 开始前读 [本仓 README](README.md)，按任务查阅对应 `script/`、`params/`、`export/` 和测试入口。
- 本仓负责本地链编排与部署；协议仓是只读输入，变更目标源码时转到其所属仓库处理。
- 自动化不得 bootstrap、清理或回滚开发者使用的默认 8545 链；本地集成验证使用独立端口并按 README 的隔离路径运行。
- 修改部署顺序、地址或验收时核对 [规格文档结构与迁移规则](https://github.com/LOVE20BSC/matt-gov/blob/main/docs/specification-structure.md)、[仓库关系](https://github.com/LOVE20BSC/matt-gov/blob/main/docs/repositories.md) 与 [跨仓验收标准](https://github.com/LOVE20BSC/matt-gov/blob/main/docs/acceptance.md)。
- 使用 `make preflight`、`make build`、`make test` 和 `make verify` 验证相关改动；完整链路按 README 的 `make bootstrap PORT=<独立端口>` 执行。
