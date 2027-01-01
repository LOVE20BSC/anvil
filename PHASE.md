# 本机阶段控制

在 `anvil/` 中指定本仓启动的独立端口。以下以 8572 为例，已有部署时跳过第一行。

```bash
make bootstrap PORT=8572
make phase PORT=8572
```

命令先核对进程归属，再连接 `127.0.0.1`，核对链 ID 31337 和该端口导出的 Phase 合约。8545 留给人工链。场景和阶段命令共用端口写锁，浏览器操作请等命令结束。

| 命令（均需加 `PORT=8572`） | 效果 |
| --- | --- |
| `make phase` 或 `make phase-status` | 查看阶段区间、剩余块数、下阶段预计长度、出块模式和最近校准。加 `JSON=1` 查看最近十条观测 |
| `make phase-pause` | 暂停出块，新交易留在交易池 |
| `make phase-auto` | 有交易才出块，空闲时阶段保持静止 |
| `make phase-resume` | 恢复部署后的默认速度，每 9 秒一块 |
| `make phase-speed SECONDS_PER_BLOCK=3` | 按实际时间每 3 秒出一块，间隔须为正整数 |
| `make phase-mine BLOCKS=5` | 立即挖 5 块并打包待处理交易，省略 `BLOCKS` 时挖一块 |
| `make phase-next` | 停在紧邻的下一阶段首块，核对高度和阶段 |
| `make phase-sync` | 发送 `Phase.sync()`，挖一块并核对回执与同步事件 |
| `make phase-sample SECONDS_PER_BLOCK=2` | 在两次观测间按每块 2 秒推进链上时间，核对校准结果 |

`mine`、`next`、`sync` 和 `sample` 执行后保持手动模式。`SECONDS_PER_BLOCK` 指每块推进的链上秒数，默认 1，暂停等待时间不计入。`sample` 要求正整数，另三条命令也支持 0 秒。

## 观察速度如何影响下一阶段

```bash
make phase-sample PORT=8572 SECONDS_PER_BLOCK=2
make phase-sample PORT=8572 SECONDS_PER_BLOCK=1
make phase-sample PORT=8572 SECONDS_PER_BLOCK=3
make phase-next PORT=8572 JSON=1
make phase-auto PORT=8572
```

下表取自旧配置下的一次本机实验，目标 120 秒、初始 120 块、调整阈值 10%。起始区块随暂停时机变化。

| 秒/块 | 两个观测区块 | 区块差 / 时间差 | 同步阶段 | 该阶段 → 下一阶段块数 |
| ---: | --- | --- | ---: | --- |
| 2 | 201 → 322 | 121 块 / 242 秒 | 3 | 120 → 60 |
| 1 | 322 → 383 | 61 块 / 61 秒 | 4 | 60 → 120 |
| 3 | 383 → 504 | 121 块 / 363 秒 | 5 | 120 → 40 |

本例中 `phase-next` 停在第 6 阶段首块 541。调速改变出块间隔，阶段长度经同步校准后从下一阶段生效。计算规则见 [Core 的同步与校准](https://github.com/LOVE20BSC/core/blob/main/docs/specs/03-phase.md#同步与校准)。

同步前先处理交易池中的待处理交易。`sync` 按交易入块的阶段记录，处于末块时会记入下一阶段。该阶段已有观测时，命令拒绝重复发送。

`sample` 复用最新区块上的同步记录，缺少记录时先发送基准交易。脚本随后推进到满足观测间隔的阶段并再次同步。实验会保留交易和观测。[阶段控制脚本](script/phase.py)

## 独立验证

在已部署的独占测试链上运行 `python3 test/phase_test.py --port 8572 -v`。测试结束后恢复快照和原出块模式。省略 `--port` 仅运行离线用例。
