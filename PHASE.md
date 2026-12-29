# 本机阶段控制

选一个独立端口。以下命令在 `anvil/` 运行，已有该端口的部署时从第二行开始。

```bash
make bootstrap PORT=8572
make phase PORT=8572
make phase-pause PORT=8572
make phase-mine PORT=8572 BLOCKS=1
make phase-next PORT=8572
make phase-auto PORT=8572
```

控制命令使用本仓启动的 `127.0.0.1`、链 ID 31337、`.anvil/<port>/export/deployments/anvil31337_dev.json` 中的 Phase 地址。查询和写入都要求显式给出独立端口，在调用 RPC 前检查进程归属并拒绝 8545。导出内的规范 `rpcUrl` 不参与连接。CLI 与场景命令共用端口写锁，浏览器直接操作时请等当前命令结束。

| 命令（均需加 `PORT=8572`） | 效果 |
| --- | --- |
| `make phase` 或 `make phase-status` | 查询高度、时间戳、阶段区间、下一阶段首块和预计长度、剩余块数、出块方式与最近校准。加 `JSON=1` 查看最近十条观测。 |
| `make phase-pause` | 手动出块。已发送的交易留在交易池，挖块后查看回执。 |
| `make phase-auto` | 有交易才出块，适合测试页面操作并让空闲时的阶段保持静止。 |
| `make phase-resume` | 恢复 bootstrap 默认的每秒一块，空闲时也出块。 |
| `make phase-speed SECONDS_PER_BLOCK=3` | 实时定时出块，间隔为正整数秒。仅定时模式按剩余块数乘间隔估算等待时间。 |
| `make phase-mine BLOCKS=5` | 立即挖指定块数，默认一块。挖块会打包待处理交易。 |
| `make phase-next` | 先暂停，读取 `phaseInfo(currentPhase()+1)`，精确停在下一阶段首块并核对高度与阶段。 |
| `make phase-sync` | 使用节点解锁的本地部署账户发送 `Phase.sync()`，挖一块，核对回执及 `PhaseSynchronized` 事件。 |
| `make phase-sample SECONDS_PER_BLOCK=2` | 在两个有效观测之间按设定时间步长快速挖块，核对链上校准结果。 |

`mine`、`next`、`sync`、`sample` 会切换并保持手动模式。可加 `SECONDS_PER_BLOCK` 指定每块推进的**链上秒数**，默认 1。首块时间戳从上一块起算，暂停时等待的墙钟时间不会计入本次推进。`mine`、`next`、`sync` 还支持 0 秒来测试同秒多块。Anvil 1.8.1 的定时出块与交易自动出块是两种模式，暂停时须分别调用 `anvil_setIntervalMining(0)` 和 `anvil_setAutomine(false)`。

## 观察速度如何影响下一阶段

```bash
make phase-sample PORT=8572 SECONDS_PER_BLOCK=2
make phase-sample PORT=8572 SECONDS_PER_BLOCK=1
make phase-sample PORT=8572 SECONDS_PER_BLOCK=3
make phase-next PORT=8572 JSON=1
make phase-auto PORT=8572
```

在目标 120 秒、初始 120 块、阈值 10% 的本地配置上，一次真实运行得到下表。开始区块取决于暂停时机。

| 秒/块 | 两个观测区块 | 区块差 / 时间差 | 同步阶段 | 该阶段 → 下一阶段块数 |
| ---: | --- | --- | ---: | --- |
| 2 | 201 → 322 | 121 块 / 242 秒 | 3 | 120 → 60 |
| 1 | 322 → 383 | 61 块 / 61 秒 | 4 | 60 → 120 |
| 3 | 383 → 504 | 121 块 / 363 秒 | 5 | 120 → 40 |

此时 `phase-next` 停在第 6 阶段首块 541，该阶段区间为 `[541, 581)`。即使仅剩一块或阶段长度为一块，执行一次 `next` 也只跨到紧邻的下一阶段。手动 `sync` 按交易实际入块阶段计，当前处于末块时会记录到下一阶段。若预计入块阶段已有观测，CLI 会拒绝重复发送。同步或实验前需先处理交易池中的待处理交易。

阶段随区块前进。每阶段全局只有第一次 `sync` 写入观测，某代币在该轮首次成功推举也会触发同步。合约从历史观测中取与本次区块差**严格大于**本阶段长度 `L` 的最近一条。没有合格观测或时间差为零时保留当前长度。其余情况计算

```text
observed = floor(区块差 × TARGET_SECONDS / 时间差)
deviation = floor(abs(observed - L) × 10^18 / L)
```

只有 `deviation > ADJUST_THRESHOLD` 才从下一阶段起采用 `max(1, observed)`。调速本身只影响出块。查询以合约实际记录的阶段区间为准。

`sample` 使用当前头块上的同步作为基准；若头块未同步，会发一次基准交易，必要时先推进到可同步的阶段。基准落在区块 `B` 后重新读取下阶段首块 `S` 与长度 `L1`，令第二次同步落在 `max(S, B + L1 + 1)`。这样即使第一笔已改变预计长度，也能满足严格的区块差条件。操作会真实推进链并保留观测及交易。

## 独立验证

```bash
python3 script/phase.py --port 8572 --json status
python3 script/phase.py --port 8572 sample --seconds 2
python3 test/phase_test.py --port 8572 -v
```

最后一行在已部署的独占测试链上使用临时快照，覆盖定时、暂停、交易触发、精确推进、校准和最短一块阶段，结束后恢复快照及原出块模式。测试期间请暂停其他写入。省略 `--port` 仅运行离线用例。
