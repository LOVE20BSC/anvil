# LOVE20BSC — 本地链（`anvil31337_dev`）

运行一条命令即可启动本地 Anvil 节点，并完成**整套协议部署、初始数据写入、导出和验证**：

```bash
make bootstrap
```

链参数为 **chainId 31337**、`http://127.0.0.1:8545`、`--accounts 20 --block-time 1 --gas-limit 60000000
--code-size-limit 100000 --base-fee 1000000000`（参数见
[`params/anvil31337_dev/network.params`](params/anvil31337_dev/network.params)；bootstrap 以 automine 模式启动，验证后再开启定时挖矿，详见 §2）。

端口通过 `PORT=…` / `ANVIL_PORT=…` 设置。**8545 是默认的“人工链”**，开发者的浏览器钱包可能连接在这条链上，自动化任务不得访问或操作它。前端 `pnpm e2e` 默认复用 **8614** 上已部署并写入场景的隔离链。首次运行请先[准备前端测试场景](#前端端到端测试)。

默认端口 8545 的 PID 和日志保存在 `.anvil/`，Foundry 输出保存在 `out/`、`cache/` 和 `broadcast/`，导出文件保存在 `export/`。其他端口的运行文件、夹具、Foundry 输出和导出文件都保存在 `.anvil/<port>/` 下。例如，`make stop PORT=8555` 和 `make clean PORT=8555` 只影响 8555 上的部署。

PID 文件保留原有的前三个字段 `PID HOST PORT`，并追加一个根据可移植的 `ps` 进程启动标识计算出的 `START_ID`。只有进程启动标识仍匹配、可执行文件确切为 `anvil`，且命令行包含完全匹配的 chain-id、host 和 port 选项和值时，stop 和 clean 才会向该进程发送信号。stop 最多等待该进程退出 5 秒。超时或发送信号失败时会保留 PID 文件。启动前会清理已退出进程的完整过期记录。仍在运行或无法验证的记录会在日志被截断前阻止启动。仍在运行的旧式三字段记录无法证明 PID 未被系统重新分配，因此会原样保留，`make clean` 也会在删除运行或构建产物前中止。

启动清理使用同样的一次性 SIGTERM 和有时限等待。如果就绪检查失败时，带有已记录身份的进程仍在运行，则保留其四字段 PID 记录和日志以便恢复。如果启动身份采集失败，且已知子进程在限时等待后仍未退出，仓库会保留三字段 `PID HOST PORT` 证据记录和日志。请先检查两者并自行终止该进程，再移除记录并重试。

兄弟仓库（`core/`、`action/`、`group-chat/`、`libs/`、`dex/`、`periphery/`、`tools/`）均为**只读输入**。本仓库不会向这些仓库写入内容。其 Solidity 源码通过 `.siblings/*` remapping 编译。UniswapV2 的 **Factory/Router/Pair** 创建字节码直接从 `dex/build/` 读取，不会重新编译。例外是 `WETH9Configurable`：本仓库导入并编译其源码（`dex/script/WETH9Configurable.sol`），再通过 `new WETH9Configurable(...)` 部署；不会从 `dex/build` 读取 WETH 字节码。

---

## 1. 快速开始

```bash
# 在本目录运行（需要将 ~/.foundry/bin 加入 PATH）
make stop && make clean && make bootstrap   # 约 45–50 秒，始终从全新链开始
make verify             # 仅重新运行检查
make stop               # 停止本仓库启动的 8545 Anvil
make clean              # 停止 8545 Anvil，删除构建/导出产物和 8545 运行状态
make bootstrap PORT=8555   # 在 8545 旁启动第二条链，导出到 .anvil/8555/export/
make stop PORT=8555        # 停止 8555 链并保留其产物
```

**只有在全新链上才能复现地址簿。** 如果已有任何链正在运行，`make bootstrap` 会拒绝启动，并在首笔交易前断言区块为 0、部署者 nonce 为 0、且不存在 Multicall3（`make fresh`）。已使用过的链不会被导出：`script/export.py` 会再次检查 DeployLibraries 广播从 nonce 0 开始，且 DeployLocal 紧接其后。不要通过设置 nonce 让链上地址匹配已提交的地址簿，地址始终由部署顺序决定。

其他端口：Anvil 将 host/port 视为链的身份，本仓库据此生成所有 RPC URL。运行状态按端口隔离，因此第二条链可以与开发者使用的 8545 并行运行，双方的 `make stop` 都不会误停另一条链：

```bash
make bootstrap PORT=8555        # 同时更改 Anvil 进程端口和所有 RPC URL
make stop PORT=8555             # 只停止 8555 链（PID 文件：.anvil/8555/anvil.pid）
make bootstrap HOST=0.0.0.0     # 绑定所有网络接口
```

运行要求：`forge` / `cast` / `anvil` **1.8.1+**（位于 `~/.foundry/bin`）、`python3`（仅用标准库）、`bash`、`make`、`shasum`。不需要 Node、npm 或 `just`。

兄弟仓库的前置条件：`dex/build/` 必须存在（见[§8](#8-外部输入与本仓库的边界)）。其他 ABI 产物来自此次部署自身的 Foundry 输出。

---

## 2. `make bootstrap` 的执行过程

| # | 步骤 | 命令 | 产物 |
|---|---|---|---|
| 1 | 前置检查 | `make preflight` | 检查工具链、兄弟仓库、产物和 Multicall3 交易校验和，并建立 `.siblings/` 符号链接 |
| 2 | 空投夹具 | `make fixture` | 所选端口的快照（10 个账户、证明和 Merkle Root） |
| 3 | 构建 | `make build` | 使用本项目和只读兄弟仓库源码运行 `forge build` |
| 4 | 启动 Anvil | `make anvil` | 在 `ANVIL_PORT` 上启动链 ID 31337（默认 8545）并开启自动挖矿；运行状态位于 `.anvil/`（8545）或 `.anvil/<port>/`；**bootstrap 拒绝复用任何正在运行的链** |
| 5 | 全新链检查 | `make fresh` | 要求部署者 nonce 为 0 且没有 Multicall3（bootstrap 也要求区块为 0）；若链已使用则明确失败 |
| 6 | Multicall3 | `make multicall3` | 使用上游预签名交易部署到固定地址 `0xcA11bde05977b3631167028862bE2a173976CA11` |
| 7 | 链接库 | `make libraries` | 所选 Action 源码依赖的库及其地址簿 |
| 8 | 部署 | `make deploy` | WETH、Uniswap V2、八步 Core 部署、六个 Action 合约、十二个 Group Chat 合约，最后部署 BatchTransfer 和 LOVE20Hub |
| 9 | 写入初始数据 | `make seed` | 推进至创世空投开放轮次、执行空投铸造、创建 5 个成员身份 NFT、写入流动性质押和治理质押，并补充 ETH |
| 10 | 导出 | `make export` | 重新检查 nonce 顺序后，为所选端口导出部署 JSON、ABI 和快照 |
| 11 | 验证 | `make verify` | 执行链上 `cast` 断言，并将运行时字节码 Keccak-256 指纹写入本地忽略文件 `$EXPORT_DIR/VERIFIED.md`；失败时返回非零状态 |
| 12 | 定时挖矿 | `anvil_setIntervalMining 1` | 将链切换到 `--block-time 1`，供前端和阶段时钟使用 |

bootstrap 期间 Anvil 使用 **automine**（一笔交易对应一个区块），只在最后开启定时挖矿。这样两次全新部署会产生逐字节相同的导出文件，地址和区块高度都一致，同时不会改变完成后的链对前端的运行方式。

在适用的步骤中，各步骤均可单独运行且具有幂等性（`preflight`、`fixture`、`anvil`、`multicall3`、`libraries`、`export`、`verify`）。每次部署中的 `deploy` + `seed` 只能运行一次：再次运行 `make deploy && make seed` 会在新地址部署一套*全新的*合约（旧合约会留在链上成为孤立合约，在一次性测试链上没有影响，地址簿也会被重写）。

---

## 3. 部署顺序

```
Multicall3                      固定地址，使用上游签名交易
WETH9Configurable               dex/script/WETH9Configurable.sol，源码由本仓库编译
UniswapV2Factory                dex/build 产物（不重新编译），feeToSetter = 0（锁定手续费）
UniswapV2Router02               dex/build 产物（不重新编译），（factory，WETH）
Phase                           ← DeployCore._deployContracts() 从此处开始
AirdropDistributor              由 DeployCore 部署，配置创世代币和 Merkle Root
Launch                          创建 LOVE20Token 及其空的 Uniswap 交易对
MemberNFT
Stake
Submit
Vote
Mint
LpExecutor
GroupManager
GroupJoin                       绑定 GroupManager，链接 GroupJoinStorage
  └─ GroupMemberRelation        由 GroupJoin 在构造时创建，双向绑定
GroupActionExecutor             绑定 Mint、GroupJoin，链接 GroupActionVerify、GroupActionRewards
GroupServiceExecutor            链接 GroupServiceMemberRewards、GroupServicePartners
GroupAdmin
GroupChat
GroupChatBanList
AdminBanSource
GovVotedBanSource
GroupMember
GroupMemberScopeSource
GroupJoinScopeSource
TokenMainManager
TokenGovManager
GroupActionMainManager         按 action 的 proposalExecutor 记录 executor；链群主群（TYPE_CODE "am"）
GroupActionGovManager          按 action 的 proposalExecutor 记录 executor；链群治理群（TYPE_CODE "ag"）
BatchTransfer                   ← DeployLocal 追加的 periphery/tools 部署段开始
LOVE20Hub(Stake)
```

**`BatchTransfer` 和 `LOVE20Hub` 特意追加在部署顺序的末尾。** 同一部署者通过 `CREATE` 创建的合约地址取决于其 nonce。插入一笔部署交易会改变该账户后续创建的合约地址，因此这两个模块放在整套协议之后、`_writeAddresses` 之前。`BatchTransfer`（tools）没有构造参数，也不依赖协议。`LOVE20Hub`（periphery）只接收 `STAKE_ADDRESS`，并从 `Stake` 派生 router、factory、launch、memberNFT、wrapped-native 和 DEX 费率配置。

`DeployCore._deployContracts` 在 `Phase` 和 `Launch` 之间部署 `AirdropDistributor`。`DeployLocal` 在 `CoreConfig` 中传入创世 Merkle Root、铸造起始轮和快照 URI，并从 Core 部署结果读取分发器地址。`LOVE20Token` 构造函数将全部 `LAUNCH_AMOUNT` 铸给该分发器。

**Core 的顺序由其所属兄弟仓库决定。** `DeployLocal` 继承自 `core/script/deploy/DeployCore.s.sol` 中的 `DeployCore` 并调用其 `_deployContracts`，所以 `DeployCore._predictAddresses()` 中的 CREATE nonce 预测（`AirdropDistributor = nonce+1`、`Launch = nonce+2`、`MemberNFT = nonce+3`、`Vote = nonce+6`、`Mint = nonce+7`）与实际部署使用同一条代码路径，其中包含预测不匹配时明确失败的 `require`。`_predictor()` 被重写为从环境变量读取 `DEPLOYER_ADDRESS`，而不是读取 `msg.sender`，以确保它与广播账户一致。

---

## 4. 地址簿

Python 回归测试核对 `export/` 中的合约和[链接库](#7-链接库)地址键。链群行动主群和治理群分别使用 `GROUP_ACTION_MAIN_MANAGER_ADDRESS` 和 `GROUP_ACTION_GOV_MANAGER_ADDRESS`。

不要手工修改导出文件中的地址。应在隔离的全新链上重新部署并生成地址簿。`make verify` 每次都把本次链上观测写入所选 `$EXPORT_DIR/VERIFIED.md`，该运行报告留在本地。

`siblings.lock` 固定已接受的 Core、Action 和 Group Chat 提交，以及未变更的 Libs、DEX、Periphery 和 Tools 提交。设置 `PINNED=1` 时，会从这些干净的源码快照构建并部署。

**全新链上的地址和区块高度具有确定性。** Bootstrap 使用 automine 和 `--slow`，确保每笔交易恰好占用一个区块，区块编号从 1 开始。两次运行 `make stop && make clean && make bootstrap` 会产生逐字节相同的 `export/deployments/anvil31337_dev.json`（可用 `sha256sum` 验证）。部署完成后链恢复为每秒出一个区块，只有 *bootstrap 后*的活动会改变区块高度。

部署者从 CREATE nonce 0 开始。这里有意不提供“起始 nonce”参数：非零起点属于错误，不是可选配置（见 `params/anvil31337_dev/accounts.params`）。本仓库**不会重新编译** `UniswapV2Factory` / `Router02` / `Pair` 创建字节码，而是读取已发布的 dex 产物，并将其哈希与 `dex/script/deploy/DeployUniswapV2.s.sol` 中的常量（`PAIR_INIT_CODE_HASH`、`FACTORY_CREATION_HASH`、`ROUTER_CREATION_HASH`）核对，因为 Pair 的 init-code 哈希嵌入在 Router 中。`WETH9Configurable` 则由本仓库从 `dex/script/WETH9Configurable.sol` 编译并部署。

---

## 5. 导出内容

默认端口将文件写入 `export/`。`make bootstrap PORT=8566` 和 `make export PORT=8566` 将文件写入 `.anvil/8566/export/`。针对 8566 同步前端时，先在该端口生成场景，再在前端仓库运行 `pnpm sync:anvil -- ../anvil/.anvil/8566/export`。

```text
export/
├── deployments/anvil31337_dev.json    前端地址簿
├── abis/<Contract>.json               从本次部署产物导出的 34 个 ABI 数组
├── airdrop/anvil31337_dev.json        含证明的快照（fixtures/airdrop/… 的副本）
└── VERIFIED.md                        本地生成的单次验证报告（Git 忽略）
```

`export/deployments/anvil31337_dev.json`:

```jsonc
{
  "network": "anvil31337_dev",
  "chainId": 31337,
  "rpcUrl": "http://127.0.0.1:8545",
  "deployer": "0xf39Fd…2266",
  "deployBlock": 37,
  "contracts": { "Launch": { "address": "0x…", "blockNumber": 24, "group": "core" }, … },
  "addresses": { "LAUNCH_ADDRESS": "0x…", … },      // 与 params 文件使用相同的键
  "libraries": { "GroupJoinStorage": "0x…", … },
  "provenance": { "version": 1, "repos": { … }, "abiSha256": { … }, "dexArtifactSha256": { … } },
  "uniswapV2": { "factory": "0x…", "router02": "0x…", "weth": "0x…", "pair": "0x…", "feeTo": "0x0000000000000000000000000000000000000000", "pairInitCodeHash": "0x96e8…" },
  "airdropDistributor": {
    "address": "0x…", "token": "0x…", "merkleRoot": "0x…", "totalShare": "1000000000000000000",
    "accountCount": "10", "claimableFromRound": 2,
    "totalClaimedShare": 500000000000000000, "totalRemainingShare": 500000000000000000,
    "totalClaimedAmount": 500000000000000000000000000, "remainingAmount": 500000000000000000000000000,
    "snapshotUri": "https://love20bsc.github.io/core/script/network/anvil31337_dev/airdrop.json",
    "intendedSnapshotUri": "https://love20bsc.github.io/core/script/network/anvil31337_dev/airdrop.json",
    "snapshotFile": "export/airdrop/anvil31337_dev.json"
  },
  "params": { "tokenName": "TestLOVE20@TestWETH", "phaseOriginPhaseBlocks": 120, "phaseTargetSeconds": 120 }
}
```

`snapshotFile` 是快照**在本仓库中的路径**，相对于仓库根目录：
默认端口下为 `export/airdrop/<profile>.json`，覆盖导出目录时为
`.anvil/<port>/export/airdrop/<profile>.json`（见下文）。它不是前端仓库中的路径，前端会将自己的快照副本打包。

`deployer`、`params.*` 和 `uniswapV2.feeTo` 都是实际数据，不是运行 `make export` 时 shell 环境的回显：`export.py` 从部署广播回执中读取部署者（如果设置了 `DEPLOYER_ADDRESS`，还会断言两者一致），使用 `make deploy` 记录的公开配置，并通过运行中的节点调用工厂的 `feeTo()` 和 `feeToSetter()`。若 `feeTo` 非零，导出会保留该值并发出警告；此配置中的 `feeToSetter = address(0)` 锁定使其保持为零，`make verify` 会同时断言链上值和导出值。缺少输入时导出会失败，不会写入 `""` / `0` 占位值。即使通过一次性的 `PORT=` 覆盖在其他端口启动了链，`rpcUrl` 仍使用 `network.params` 中该配置文件的规范端点（`http://127.0.0.1:8545`，即全新 `make bootstrap` 使用的地址）。

导出的 ABI 包含：`MemberNFT`、`LOVE20Token`、`Launch`、`Stake`、`Submit`、`Vote`、`Mint`、`Phase`、
`AirdropDistributor`、`LpExecutor`、`GroupManager`、`GroupMemberRelation`、`GroupJoin`、
`GroupActionExecutor`、`GroupServiceExecutor`、`GroupChat`、`UniswapV2Router02`、
`UniswapV2Factory`、`UniswapV2Pair`、`Multicall3`，以及 `WETH9`（界面需要
`deposit()` / `withdraw()`）、`GroupActionMainManager`、`GroupActionGovManager`、`BatchTransfer`（tools）和 `LOVE20Hub`（periphery）。

`make deploy` 保存 ABI 数组、公开配置元数据，以及 Forge 读取的空投夹具 SHA-256。广播成功后，`make seed` 使用同一夹具，并记录账户数和成员数。`make export` 会验证广播和夹具哈希，并使用已记录的参数，包括 `coreParams` 和初始数据写入时的账户数。部署 JSON 记录每个 ABI 和三个已发布 DEX 产物的 SHA-256。源码记录涵盖 Anvil 和七个被选用的兄弟仓库检出。干净源码记录为 `kind: "commit"` 和提交 SHA。工作树源码记录为 `kind: "working-tree"`、基准提交和变更指纹。Anvil 指纹不包含生成的导出内容。

对于缺少这些记录的旧导出，在全新链上运行 `make bootstrap` 重新生成。准备提交的导出应使用已提交的源码。同步到客户端后，在前端仓运行 `pnpm abis:check` 检查部署锁与 ABI 摘要。

### 将非默认端口的部署产物写入默认导出目录

已提交到 `export/` 的部署产物可以来自非默认端口。链上观测报告保留在本地文件 `$EXPORT_DIR/VERIFIED.md`，历史部署源码记录见部署 JSON：

```bash
jq '.provenance.repos' export/deployments/anvil31337_dev.json
```

直接运行 `make bootstrap PORT=<port>` 会将部署产物和本地报告写入 `.anvil/<port>/export/`。若要将该次部署产物写入本仓库的默认导出目录，将 `EXPORT_DIR` 指向 `export/`。所有子命令都会遵循这个覆盖值，`script/verify.sh` 也会继承该值，运行报告写在 `$EXPORT_DIR/VERIFIED.md`，不随部署产物提交。以下命令仅以 **9010 作为非默认端口示例**：

```bash
# 在 anvil/ 中运行：在示例端口启动全新链，并直接将产物发布到 export/
EXPORT_DIR="$PWD/export" make bootstrap PORT=9010
# 对仍在运行的该链重新执行检查（在 export/VERIFIED.md 写入本次运行报告）
EXPORT_DIR="$PWD/export" make verify PORT=9010
```

请选择一个空闲端口。`make bootstrap` 拒绝复用运行中的链，因此这条路径不会影响开发者的 8545 链。使用相同源码和配置时，全新链上的 bootstrap 会生成相同的合约产物、地址和区块高度。本地验证报告会记录所选端口和时间戳，每次检查都会覆盖所选目录中的旧报告。部署 JSON 保留该配置的规范 `rpcUrl`（`http://127.0.0.1:8545`）。`snapshotFile` 相对于 Anvil 仓库根目录，指向 `EXPORT_DIR` 所选导出目录中的快照。

准备提交的导出应从干净且已提交的源码树生成。干净源码记录为 `kind: "commit"` 和提交 SHA；未提交的检出记录为 `kind: "working-tree"`、基准提交和变更指纹。先提交源码，再单独生成并提交更新后的导出。Anvil 计算源码指纹时会排除 `export/`，所以来源提交早于导出提交是合理的。记录的来源反映实际使用的提交和工作树；为何它可能不同于当前 HEAD，见[固定兄弟仓库](#pinned-siblings-opt-in-make-bootstrap-pinned1)一节。

---

## 6. 初始链上状态

`script/SeedFlow.s.sol` 会以**真实最终用户**身份运行，每个初始账户都用自己的密钥签署交易。初始数据写入过程中不使用 `deal`、`anvil_setStorageAt` 或任何伪造状态的操作。

| 项目 | 方式 | 验证运行结果 |
|---|---|---|
| ETH | 账户 #0 为每个初始账户补足至 `SEED_ETH_PER_ACCOUNT`（100 ETH）；流动性成员的目标余额为 `SEED_ETH_PER_ACCOUNT + SEED_LIQUIDITY_PARENT_TOKEN_AMOUNT`（100 ETH，用于包装后质押）`+ SEED_GAS_ALLOWANCE`（签署交易所需的 0.2 ETH），即 200.2 ETH。`SEED_ETH_PER_ACCOUNT` 指初始数据写入后必须保留的余额，而非转出的金额 | 5 个账户余额均 ≥ 100 ETH（Anvil 已为其注入 ETH，因此通常无需补充） |
| 铸造起始轮 | `script/local.sh` 在写入初始数据前挖到 `claimableFromRound`（= 绝对配置 `GENESIS_AIRDROP_CLAIMABLE_FROM_ROUND` = **2**）；`SeedFlow` 会再次断言轮次 | bootstrap 结束于**第 2 阶段**（区块 121），而非第 1 阶段 |
| 空投铸造 | 前 `SEED_MEMBER_COUNT`（5）个账户各自使用自己的密钥调用 `AirdropDistributor.claim(token, share, proof)`（`msg.sender` 即发起铸造的账户） | 5 个账户各铸造 1 亿枚代币，共 5 亿枚；账户 5–9 保留未铸状态，供**空投界面**测试 |
| MemberNFT | 上述 5 个账户各自完成空投铸造后，调用 `approve` + `mint("Testdev-member-<i>")`（名称按原样保存） | 创建 5 个身份，编号 1–5；首次铸造销毁 900 枚代币，后续按当时的未铸造供应量重新计算，销毁量略有增加 |
| 流动性和治理 | 账户 #0 包装 100 ETH → `WETH.deposit`，授权 `Stake` 后调用 `Stake.stakeLiquidity(token, 2e23, 1e20, 1, 1, deadline)` | 交易对储备为 **200 000 枚代币 / 100 WETH**（价格为 2000 枚代币/ETH），`Stake` 获得 4472.135954999579391818 枚 LP |

`Launch._ensurePair()` 会创建储备为零的交易对。首次调用 `Stake.stakeLiquidity` 为交易对注入资产，并使成员编号 1（Anvil 账户 #0）获得等于流动性质押份额乘以承诺等待阶段数的治理权。初始设置使用一个阶段，所以该成员的治理权等于其质押份额，可立即用于推举提案和投票。

空投夹具包含 **10 个账户**（Anvil 索引 0–9），每个账户有 **1e17 份额**，合计 1e18，因此空投页面同时具备已铸造（0–4）和可铸造（5–9）状态供测试。铸造数量从分发器持有的 `LAUNCH_AMOUNT` 余额中计算，公式为 `balanceOf(distributor) * share / remainingShare`。本次验证中，前 5 个账户各铸造 1 亿枚代币（`1e26` 个最小单位），初始数据写入后分发器剩余 5 亿枚（`5e26` 个最小单位）。

**快照 URI 在部署时固定。** `core.params` 提供 `GENESIS_AIRDROP_SNAPSHOT_URI`，指向
`https://love20bsc.github.io/core/script/network/anvil31337_dev/airdrop.json`。`DeployLocal` 将该值传入分发器构造函数；seed 和 verify 会核对链上值与配置是否一致。创世代币的 `launcherMemberId` 仍为 `0`，因此后续仍禁止更新 URI。前端会将快照打包，并在本地文件不可用或 Merkle Root 不匹配时使用 URI。所选链的导出记录部署时配置的 URI。

---

### 链群行动与合伙分账

在空闲的独立端口上部署后运行场景。场景命令会核验本仓记录的本机 Anvil 进程、链 ID 和端口，拒绝默认人工链。已有完整场景时，可直接运行 `make scenarios-check PORT=8571` 只读核对分账。

```bash
make bootstrap PORT=8571
make scenarios scenarios-chat PORT=8571
make scenarios-check PORT=8571
```

[场景脚本](script/scenarios.py) 使用 Anvil 的公开本地账户通过真实交易写入。首次运行要求创世社区尚无提案且已有五个初始成员。脚本读取 Phase 的阶段起点，从第 9 轮开始写入场景，保留历史查询所需的已完成轮次。若已进入第 9 阶段或之后，则从下一阶段开始。治理者向第六个账户转账供其铸造成员身份和质押，另外五份空投仍可领取。交易失败时脚本回退本次场景的快照并恢复原出块模式。成功后切换到有交易才出块的模式，空闲时停在原阶段。重复执行会读取并核对已经生成的场景。

`.anvil/8571/export/scenarios.json` 仅记录链 ID、部署区块、历史业务轮 `round` 和六个角色各自的 `id`、地址、成员编号和链上名称。成员 #1 是链群主，#2 是行动者，#3 提供体验代币并参与合伙，#4 是主合伙人，#5 参与治理，#6 是公共验证者。

脚本从下一阶段首块开始业务轮 R。绝对轮号随启动时间变化，界面从导出读取 R。四个阶段每轮都推举并投票，四项提案的票数比为 40∶20∶25∶15。

| 阶段 | 操作 |
|---|---|
| R | 创建 #1 社群内容共创、#2 新成员答疑、#3 链群运营服务和 #4 成员体验服务，选举公共验证者 |
| R+1 | 链群 #1 激活两项行动。#3 提供 200 枚体验额度，#2 使用 100 枚参与行动 #1，另用自有 80 枚参与行动 #2 |
| R+2 | 为行动 #1 设置 #4 占 30%、#3 占 15%，行动 #2 由群主保留分成。验证者为两项行动提交第 R 轮的原始得分，`expectedRound` 传 R |
| R+3 | 对验证轮 R+1 将比例改为 25%、10%。#3 铸造服务 #3 的历史合伙激励，#4 两项均待铸造。此时验证轮 R+1 可提交得分，参与轮为 R+2 |

`make scenarios-check` 在同一区块只读复算历史轮。按 Core 的提案池和票数求出各服务激励，先扣出公共验证者份额，再应用 R+2 的链群治理权上限。提供者预算按上限后的群预算计取。行动 #1 可分账金额为非提供者预算按该行动贡献分配的金额，加上该行动回流给群主的提供者份额。每一步都按合约顺序以最小单位向下取整。脚本将两人的分成逐项与 `partnerRewardBySourceActionIdByGroupId` 及 `partnerReward` 对照，铸造后也可核对。

默认配置下的金额单位为 TestLOVE20。

| 历史轮 R | 服务 #3 | 服务 #4 |
|---|---:|---:|
| 服务激励 | 1125000.675000168750022500 | 675000.405000101250013500 |
| 上限前群预算 | 843750.506250126562516875 | 573750.344250086062511475 |
| 上限后群预算 | 843750.506250126562516875 | 210937.626562531639954218 |
| 行动 #1 可分账金额 | 543913.369826168543489139 | 138301.713415781614369982 |
| 合伙人 #4 的 30% | 163174.010947850563046741 | 41490.514024734484310994 |
| 合伙人 #3 的 15% | 81587.005473925281523370 | 20745.257012367242155497 |

运行 `make scenarios-chat` 时，群主用身份 #1 激活同名自管群聊，#1、#2 和 #3 各发一条关于社群指南的讨论消息。首次写入需要交易触发出块模式，到下阶段首块还需至少 5 个区块。再次运行只读核对前 3 条消息的发言者和原文。

用 `make phase PORT=8571` 查看当前阶段、剩余区块和出块模式。手动推进后运行 `make phase-auto PORT=8571` 恢复有交易才出块。暂停、定时调速、精确进入下一阶段和实测 `Phase.sync()` 校准的命令见[本机阶段控制](PHASE.md)。

## 7. 链接库

1. `make libraries` 从 `GroupJoin`、`GroupActionExecutor` 和 `GroupServiceExecutor` 的未链接产物读取 `linkReferences`。`DeployLibraries.s.sol` 部署所需库，将地址写入所选端口的 `libraries.json`。
2. `make deploy` 按源码和链 ID 核对库清单，通过 `FOUNDRY_LIBRARIES` 传入地址并编译 `DeployLocal.s.sol`。
3. `make export` 将库列入地址簿。[验证](#10-验证)时记录代码大小和指纹，空代码、格式错误或无效摘要均会导致失败。

链接后的产物会覆盖 `out/` 并清空 `linkReferences`。单独运行 `make deploy` 或 `make test` 时，脚本会先重新生成未链接产物。

```bash
make test   # forge build --force --deny warnings（不链接库），然后运行 python3 test/deploy_scripts_test.py
make test PINNED=1   # 执行 make pin 后，使用固定源码编译并核对链接库
```

---

## 8. 外部输入与本仓库的边界

只读输入及其在 [`remappings.txt`](remappings.txt) 中的 remapping：

```text
@core/        -> .siblings/core/src/                      @libs/        -> .siblings/libs/src/
@action/      -> .siblings/action/src/                    @forge-std/   -> .siblings/core/lib/forge-std/src/
@group-chat/  -> .siblings/group-chat/src/                @openzeppelin/contracts/ -> .siblings/core/lib/openzeppelin-contracts/contracts/
core/ action/ group-chat/ libs/ dex/  （无 @ 前缀，用于兄弟仓库脚本/产物）
periphery/ tools/                     （无 @ 前缀：LOVE20Hub 与 BatchTransfer 源码）
```

`.siblings/<repo>` 是已提交的**相对符号链接**（`../../<repo>`），并非装饰用途。使用 `../core/...` 风格的 remapping 时，Foundry 曾将同一个兄弟仓库文件按两个源单元名称编译（`../action/src/X.sol` 和 `/abs/path/action/src/X.sol`），导致重复生成 45 个产物、`vm.getCode("X.sol:X")` 出现歧义，并使链接引用无法填入。通过项目根目录中的路径引用，每个文件就只有一个源单元名称（`.siblings/action/src/X.sol`）。如果检出后符号链接丢失，`make preflight` 会重新创建。

本仓库**不会**执行以下操作：

* 不运行 `make -C ../dex build`，也不在任何兄弟仓库内运行 `forge build`，因为这些操作会写入其目录。`dex/build` 是前置条件；若缺失，preflight 会提示你自行运行所需命令。
* 不运行 `dex/script/deploy/one_click_deploy.sh`（它会重写 `dex/script/network/...`）。
* 兄弟仓库 Solidity 源码通过上面的 remapping 读取。`AirdropDistributor` 由 Core 提供。
* 不使用 keystore 或 `.account` 文件。部署密钥由 `params/anvil31337_dev/accounts.params` 中的 Anvil 助记词派生。

<a id="pinned-siblings-opt-in-make-bootstrap-pinned1"></a>

### 固定兄弟仓库（可选：`make bootstrap PINNED=1`）

默认使用当前检出的兄弟仓库。使用固定模式时，从 [siblings.lock](siblings.lock) 指定的七个提交创建只读 Git 工作树，按这些版本构建。

```bash
make pin                                     # 按 siblings.lock 中的提交创建 .siblings-pinned/<repo>
make pin-status                              # 逐仓比较 lock、固定检出和当前 HEAD（并显示 PINNED=1 是否就绪）
make bootstrap PINNED=1 PORT=8580            # 从固定 worktree 构建/部署；不会触及 8545
make unpin                                   # 移除 git worktree 并删除 .siblings-pinned/
make pin-lock                                # 更新：根据当前 HEAD 重写 siblings.lock
```

`siblings.lock` 为固定模式记录七组 `url`/`sha`。每次部署都会在其导出的 `deployments/anvil31337_dev.json` 中通过 `provenance.repos` 记录实际使用的源码。

已提交的部署 JSON 中可能出现以下两种情况，容易被误判为版本漂移：

* **固定源码可能落后于兄弟仓库当前 HEAD，因此导出的 ABI 可能与根据 HEAD 构建的 ABI 不同。** ABI 数组取自该次部署选择的源码。Getter 的**输入名称**会写入 ABI JSON，但不参与 selector 或 calldata 编码，因此选定源码与当前 HEAD 不同时，名称不同属于预期情况。仅凭整份 ABI 文件与当前 HEAD 构建结果有差异，不能判定为版本漂移问题；应比较 selector 和编码，或更新固定提交，从干净提交重新导出并提交结果。
* **Anvil 的来源记录可能早于导出提交。** `script/export.py` 计算 Anvil 源码哈希时会排除 `export/`。源码树干净时，部署记录将 `provenance.repos.anvil` 标为 `kind: "commit"`，并记录源码 SHA。因此可以在之后单独提交重新生成的导出，而不改变其中记录的源码来源。若从另一个源码提交重新运行 `make bootstrap`，记录也会随之更新。应在部署 JSON 中检查 `provenance.repos`，不要假定它与当前 HEAD 相同。若要复现已提交源码，先检出其中记录的提交。

`PINNED=1` 与默认模式的差异如下（全部由 `script/local.sh` 处理；默认 `PINNED=0` 保持原有行为）：

* **Remapping。** `FOUNDRY_REMAPPINGS` 会从 `remappings.txt` 的每一行生成，并将 `.siblings/` 改为 `.siblings-pinned/`。Forge 的配置和环境 remapping 优先级高于 `remappings.txt`，并按上下文去重，因此实时仓库的条目会失效，不会读取实时兄弟仓库文件。（变量值以换行分隔：Forge 1.8.1 每行解析一条 remapping；若用逗号连接，则会被解析为一条无效 remapping。）
* **dex 创建字节码。** `../dex` 将 `build/` 加入 gitignore，所以固定 worktree 中起初没有该目录。`make pin` 会将 `../dex/build` 以硬链接方式复制到固定的 dex worktree 旁，部署脚本通过 `DEX_ARTIFACT_ROOT` 读取它（仍会断言三个创建码哈希，因此若快照与固定 dex 提交不匹配，会明确失败）。
* **ABI 导出。** 两种模式都会从本项目的构建输出生成 ABI。固定模式还会记录固定检出，并计算该次部署选用的 DEX 产物哈希。
* **preflight** 会检查七个 worktree 是否都处于 lock 指定的提交，以及固定 dex 快照是否完整。它不会创建任何内容。若固定检出缺失或过期，会给出确切修复命令（`make pin` 或 `make unpin && make pin`）。

worktree 的存放位置，以及 `unpin` 不使用 `rm -rf` 的原因：

* 固定检出位于 `anvil/.siblings-pinned/<repo>`（由 gitignore 排除），但每个检出都通过 `git worktree add --detach` 注册在**兄弟仓库自己的** `.git/worktrees/<repo>` 中。直接删除目录会留下 Git 注册记录，所以 `make unpin` 使用 `git worktree remove --force`（并执行 `git worktree prune`）。注册 worktree 不会修改兄弟仓库的工作树或其 `git status`；`make unpin` 会打印兄弟仓库状态作为证明。
* 当固定版本和实时 gitlink 一致，且实时子模块处于该提交时，`make pin` 会在本地为 `lib/` 子模块创建分离检出。这让 Git 可以检查实际部署的源码来源。如果 remapping 使用的子模块提交不同，`make pin` 会停止。目前这些依赖是 `core/lib/forge-std` 和 `core/lib/openzeppelin-contracts`。运行 `make pin` 可以刷新较早复制的实时子模块相对 Git 指针。

更新固定版本的流程（只修改 `siblings.lock`）：

```bash
# 1. 从头验证当前源码树确实可以正常运行
make stop && make clean && make bootstrap
# 2. 记录各仓提交（任何兄弟仓工作树有未提交修改时都会拒绝，因为 lock 记录提交，而构建使用工作树）
make pin-lock
# 3. 创建新的固定检出，并验证它能复现相同链
make unpin && make pin
make bootstrap PINNED=1 PORT=8580
# 4. 比较已部署地址和区块高度
diff <(jq '.addresses, .contracts' export/deployments/anvil31337_dev.json) \
     <(jq '.addresses, .contracts' .anvil/8580/export/deployments/anvil31337_dev.json)
make stop PORT=8580
```

其余边界：`make pin` 不会 fetch，只使用本地检出中已有的提交，并会在找不到固定 SHA 时明确提示；固定源码树是快照，兄弟仓库之后更新的 `lib/` 子模块不会自动同步到固定检出，这正是需要运行 `make pin-lock` 的原因；`make clean` 会有意保留 `.siblings-pinned/`，因为它是源码检出而非构建产物。

---

## 9. 空投（Core `AirdropDistributor`）

本地部署使用 Core 的 `AirdropDistributor` 和生成的本地快照。

* 创世配置来自 `params/anvil31337_dev/core.params`：`GENESIS_AIRDROP_MERKLE_ROOT`、`GENESIS_AIRDROP_CLAIMABLE_FROM_ROUND` 和 `GENESIS_AIRDROP_SNAPSHOT_URI`。广播前，`DeployLocal` 会检查 Merkle Root 与快照夹具是否匹配。
* `claimableFromRound` 是绝对协议阶段，由 `GENESIS_AIRDROP_CLAIMABLE_FROM_ROUND` 配置（必须 >= 部署时当前阶段）。此配置在第 1 阶段部署、值为 2，因此从**第 2 阶段**开始开放铸造。`script/local.sh seed` 会挖出中间区块（只在 Anvil 中进行，且发生于部署广播后，因此不改变导出地址和区块高度），`SeedFlow` 会在空投铸造前再次断言轮次。
* 铸造接口：`claim(tokenAddress, share, proof)`。分发器将代币发送给 `msg.sender`，没有账户地址参数。`claimableAmount(tokenAddress, claimer, share, proof)` 报价预计铸造量，`isClaimed(tokenAddress, claimer)` / `claimedAmount(tokenAddress, claimer)` 查询过往铸造记录，`airdropInfo(tokenAddress)` 则通过一个结构体返回该代币的完整状态，包括 Merkle Root、铸造轮次、已铸造/剩余份额与数量，以及快照 URI。
* 铸造数量等于分发器当前余额乘以账户份额，再除以代币剩余份额，结果向下取整。
* 使用该分发器发射子币时，选择 `Callback` 并传入 Merkle Root 和铸造起始轮。[Core 集成规格](https://love20bsc.github.io/core/specs/09-airdrop-distributor.html)
* 空投夹具（`fixtures/airdrop/anvil31337_dev.json`）由 `script/gen_airdrop_fixture.py` 生成：叶节点使用双重哈希 `keccak(keccak(abi.encode(account, share)))`，内部节点按排序后的节点对计算，未配对的末尾节点直接晋升；写入前会重新验证每条证明。数值以十进制**字符串**输出（1e18 不能安全地表示为 JavaScript 数字）。
* `DeployLocal` 的部署前检查会将夹具 Merkle Root 和 totalShare 与参数比对，并要求 totalShare 等于 `1e18`。读取已存在文件时，它不会重复执行 Core 的完整快照检查，例如验证证明、accountCount、重复地址和各条份额之和；创建夹具时，本地生成器会验证证明，并拒绝重复地址和无效份额分配。
* 夹具使用供测试用的合成来源信息。铸造资格验证以 Merkle Root 为准。
* **快照 URI：**见 §6。部署时 `core.params` 提供 `GENESIS_AIRDROP_SNAPSHOT_URI`。创世代币的 URI 仍不可更新；新发射代币的 URI 则可正常更新。

---

## 10. 验证

`make verify`（`script/verify.sh`）独立于部署脚本运行：所有观测值都通过 `cast` 调用运行中的节点读取，任何一项失败都会返回非零状态。每次运行会将单次报告生成到所选 `$EXPORT_DIR/VERIFIED.md`。默认路径为 `export/VERIFIED.md`，Git 忽略此文件。

验证会检查全部 39 个导出合约条目（34 个协议合约及五个链接库）是否具有运行时代码，并记录 Keccak-256 指纹；随后核对 Router、Factory、Token、Stake、Executor、群聊和空投合约的地址绑定，以及部署 JSON 中的配置值是否与链上一致。初始数据检查覆盖成员身份、代币与 LP 余额、交易对储备、空投快照与份额、铸造起始轮、创世快照 URI、初始账户 ETH 余额和 `Multicall3.getBlockNumber()`。具体断言以 [`script/verify.sh`](script/verify.sh) 为准。指纹用于识别实际部署字节，不会自动与本地构建产物比较。

> 验证报告记录当前运行的端口、复现模式、区块高度和观测结果，并写入本地忽略文件 `$EXPORT_DIR/VERIFIED.md`。已提交的 `export/deployments/anvil31337_dev.json` 保留该配置的规范 `rpcUrl`（`http://127.0.0.1:8545`）。在全新链上使用相同源码和配置，可以复现相同地址和部署区块高度。

### 前端端到端测试

首次联调时，在 `anvil/` 按顺序准备独立链、[分账与群聊场景](#链群行动与合伙分账)。已有完整场景时保留运行中的节点，直接同步对应端口的导出。

```bash
# 在 anvil/ 中，首次准备空闲的 8614
make bootstrap PORT=8614
make scenarios scenarios-chat PORT=8614

# 在相邻的 interface-dev/ 中，同步本次部署和场景轮次
cd ../interface-dev
pnpm sync:anvil -- ../anvil/.anvil/8614/export
pnpm e2e
```

`pnpm e2e` 启动前端开发服务，默认连接运行中的 `http://127.0.0.1:8614`。Playwright 串行运行用例，写入链上数据的用例在开始时创建快照，结束时回退快照并恢复原出块模式。测试期间请让这条链由测试套件独占。部署和场景一致时，再次测试可直接运行 `pnpm e2e`。使用其他独立端口时，同步该端口的导出，并指定相应的 `LOVE20_RPC`，例如 `LOVE20_RPC=http://127.0.0.1:8566 pnpm e2e`。

---

## 11. 重新运行

```bash
# 从头运行全部步骤（停止本仓库的 Anvil，并移除构建和链状态）
make stop
make clean
make bootstrap

# 按步骤运行（顺序与 bootstrap 一致；首笔部署交易前必须通过 fresh 检查）
make preflight && make fixture && make build && make anvil && make fresh
make multicall3 && make libraries && make deploy && make seed
make export && make verify
# 然后执行：cast rpc anvil_setIntervalMining 1 --rpc-url http://127.0.0.1:8545

# 在 8545 旁启动第二条链，独立输出位于 .anvil/8556/
make bootstrap PORT=8556
cast block-number --rpc-url http://127.0.0.1:8556
make stop PORT=8556

# 查询链上状态
cast call $PHASE 'currentPhase()(uint256)' --rpc-url http://127.0.0.1:8545
cast call $MEMBER_NFT 'balanceOf(address)(uint256)' 0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266 --rpc-url http://127.0.0.1:8545
cast call $PAIR 'getReserves()(uint112,uint112,uint32)' --rpc-url http://127.0.0.1:8545
```

`make bootstrap` 拒绝复用正在运行的链；`make anvil` 也拒绝连接到本仓库未启动的链（没有与端点和已记录进程身份匹配的 `.anvil/anvil.pid`），因此不会意外污染 8545 上的其他 Anvil。两者都会打印可行的处理方式，即停止该链或使用 `PORT=` 指定其他端口。

验证部署的确定性：

```bash
make stop && make clean && make bootstrap
cp export/deployments/anvil31337_dev.json /tmp/anvil-1.json
make stop && make clean && make bootstrap
sha256sum /tmp/anvil-1.json export/deployments/anvil31337_dev.json   # 两个摘要应相同
```

重新部署后，按[前端端到端测试](#前端端到端测试)的步骤生成场景并同步最新导出。地址簿由部署交易生成，部署者 nonce 也不得手动设置。

---

## 12. 已知边界

1. **没有从真实销毁记录生成的快照。** 本地链没有部署 `Burn`，因此空投快照使用合成数据（10 个 Anvil 账户、均分份额、非零的虚构来源信息）。快照结构和哈希与规范生成器完全一致，所以空投铸造界面仍可进行真实链上测试。
2. **旧导出需要重新部署，才能提供创世快照 URI。** URI 现在是构造参数，已有 URI 为空的合约不能更新。匹配的前端内置快照仍可使用。新导出也包含供前端同步使用的公开 `coreParams`。
3. **地址确定性只适用于全新链。** 主合约按 Anvil 账户 #0 的部署顺序创建。GroupMemberRelation 由 GroupJoin 创建，两者的部署区块相同。`make bootstrap` 会断言链全新（区块 0、nonce 0、没有 Multicall3），并拒绝复用链，因此干净部署可以复现。手动在已使用的链上重新运行 `make deploy` 会产生新地址，`export.py` 会拒绝导出此类部署，前端也只通过 `pnpm sync:anvil` 消费导出。
4. **每次部署的 `make seed` 只能运行一次。** 在同一部署上运行两次，会因“夹具条目不可铸造”（首次运行已消耗份额）或 MemberNFT 名称重复而回滚。需要新初始数据时，重新运行 `make deploy && make seed` 部署一套新合约。
5. **阶段时长按区块计算。** Core 治理轮编号与阶段编号相同。初始 `PHASE_ORIGIN_PHASE_BLOCKS=120`、每秒出一块时，每阶段约 2 分钟。校准可改变后续阶段长度，实际边界以链上记录为准。链停止出块时阶段也停止推进。[Phase 规格](https://github.com/LOVE20BSC/core/blob/main/docs/specs/03-phase.md)
6. **没有 BSC 配置。** 本仓库目前只有 `anvil31337_dev`；兄弟仓库也没有 BSC 部署参数（`compatibility/` 只有 fork 配置）。
7. **必须先构建 dex。** 上游将 `dex/build/` 加入 gitignore；本仓库不会代为构建，因为这样会写入 `dex/`。

---

## 13. 目录结构

```text
anvil/
├── Makefile                     部署、场景和阶段控制命令入口
├── PHASE.md                     出块模式、阶段推进与同步校准示例
├── foundry.toml                 solc 0.8.37/osaka/200、allow_paths、fs_permissions、禁用元数据
├── remappings.txt               兄弟仓库 remapping（通过 .siblings/ 符号链接）
├── siblings.lock                `make bootstrap PINNED=1` 使用的固定提交（每个兄弟仓库各含来源地址和提交摘要）
├── .siblings/{core,action,group-chat,libs,dex,periphery,tools}   已提交的相对符号链接（只读输入）
├── .siblings-pinned/<repo>      `make pin` 创建并由 gitignore 排除的 `git worktree` 快照（PINNED=1）
├── params/anvil31337_dev/       本仓库配置，每类参数单独存放
│   ├── network.params           链 ID、Anvil 主机/端口/出块间隔/gas/base-fee
│   ├── accounts.params          Anvil 助记词、部署账户索引、初始账户范围
│   ├── dex.params               WETH 名称/符号、feeToSetter 锁定
│   ├── multicall3.params        固定地址、上游签名交易 + sha256、资金
│   ├── airdrop.params           快照路径 + 总份额 + 合成夹具来源信息
│   ├── core.params              token/phase/mint/submit/stake + 创世空投 Root/铸造起始轮/URI
│   ├── action.params            无数值参数，只记录链接库相关说明
│   ├── group-chat.params        轮次/管理员/封禁门槛/插件槽位
│   └── seed.params              成员数量、流动性、ETH 配置
├── script/
│   ├── local.sh                 流程编排（preflight|fixture|anvil|stop|multicall3|libraries|deploy|seed|export|verify|build|clean|bootstrap）
│   ├── phase.mk                 make phase 和各项阶段控制命令
│   ├── phase.py                 独立测试链的阶段查询、出块控制和校准实验
│   ├── scenarios.py             生成或核对链群行动、合伙分账和群聊场景
│   ├── pin-siblings.sh          make pin / pin-status / unpin / pin-lock（见“固定兄弟仓库”）
│   ├── DeployLibraries.s.sol    先部署链接目标库
│   ├── DeployLocal.s.sol        WETH + UniswapV2 + Core（含 AirdropDistributor）+ Action + 链上群聊
│   │                            + periphery/tools（BatchTransfer、LOVE20Hub，追加在末尾）
│   ├── SeedFlow.s.sol           推进轮次、空投铸造、创建 MemberNFT、通过 Stake 添加流动性、补充 ETH
│   ├── gen_airdrop_fixture.py   生成 Merkle 树与证明并执行自检
│   ├── export.py                生成部署 JSON、ABI 并复制快照
│   ├── verify.sh                链上断言与 Keccak-256 指纹 -> $EXPORT_DIR/VERIFIED.md（本地忽略）
│   └── lib/params.sh            .params 加载器（词法展开 1e18 写法并断言必需键）
├── fixtures/
│   ├── airdrop/anvil31337_dev.json          空投快照（10 个账户及证明）
│   └── multicall3/multicall3_signed_tx.hex  上游预签名部署交易
└── export/                      前端交付文件（§5）
```

## 14. 故障排查

| 现象 | 原因 / 处理方式 |
|---|---|
| `a chain is already running at http://127.0.0.1:8545; bootstrap only deploys onto a fresh chain` | bootstrap 有意拒绝复用链。要在同一端口重新部署，请运行 `make stop && make clean && make bootstrap`。若链使用非默认端口，请添加 `PORT=<port>`。 |
| `refusing to deploy onto a used chain: block=…, deployer nonce=…` | 当前链不是全新链（通常是复用了旧 Anvil）。运行 `make stop && make clean && make bootstrap`。不要手动设置 nonce。 |
| `deployment did not start from nonce 0`（`make export`） | 广播来自已使用过的链。请从头重新部署。导出会有意拒绝这次部署。 |
| `something is already serving chain 31337 at http://127.0.0.1:8545` | 其他进程正在使用该端口。请自行停止该进程（本仓库不会终止外部进程），或使用 `PORT=` 启动独立链（运行状态将保存在 `.anvil/<port>/`）。 |
| `pid … is live but its process identity or exact endpoint does not match` | PID 可能已被重新分配、可执行文件可能不是 `anvil`，或服务端点不同。PID 文件会保留为证据，也不会向进程发送信号。请检查 PID 记录和端点，再决定如何处理该记录。 |
| `legacy three-field record has no startup identity` | 该文件创建于进程归属校验加固前。仅凭三个字段，无法判断运行中的进程是否是复用后的 PID。请保留文件，并在手工处理进程前核对端点。 |
| `missing dex artifact: ../dex/build/...` | 请自行运行 `make -C ../dex build`（本仓库不会向 `dex/` 写入内容）。 |
| `failed to parse, too many arguments passed` | 你向命令行工具传入了多个 `--libraries` 值。请使用 `FOUNDRY_LIBRARIES`（`script/local.sh` 已使用此方式）。 |
| `fixture entry is not claimable`（`make seed`） | 此部署已运行过 seed。需要新的部署时运行 `make deploy && make seed`。 |
| `vm.getCode: multiple matching artifacts found` | `.siblings/` 符号链接缺失，Foundry 因此将兄弟仓库文件重复编译。运行 `make preflight` 重建链接，然后运行 `make clean`。 |
| 验证报错 `no code at …` | `make deploy` 之后链被重置或重启。请重新运行 `make bootstrap`（若使用非默认端口，添加 `PORT=`）。 |
| `cannot verify this repo's Anvil on 127.0.0.1:8571 using .anvil/8571/anvil.pid` | 用 `lsof -nP -iTCP:8571` 检查监听进程和 PID 记录。端口空闲时，按[前端端到端测试](#前端端到端测试)重新部署、写入场景并同步导出，再运行 `pnpm e2e`。 |

## 15. 致谢

部署输入来自[兄弟仓库](#8-外部输入与本仓库的边界)。空投使用 Core 的 [AirdropDistributor 与快照](#9-空投core-airdropdistributor)。Multicall3 部署交易由 `mds1/multicall` 上游预签名。UniswapV2 使用 `dex/build` 中的 `Uniswap/v2-core` + `v2-periphery` 产物。
