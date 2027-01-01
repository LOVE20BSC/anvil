# LOVE20BSC — 本地链（`anvil31337_dev`）

`make bootstrap` 启动本地 Anvil，部署协议、写入初始数据、导出并验证。默认链 ID 为 31337，节点地址为 `http://127.0.0.1:8545`。[网络参数](params/anvil31337_dev/network.params)

**8545 是人工链，自动化任务不得访问或操作。** 前端试用和验收请先[准备独立场景](#链群行动与合伙分账)。

---

## 1. 快速开始

将 Foundry 1.8.1+ 的 `forge`、`cast` 和 `anvil` 加入 PATH，并准备 Python 3、Bash、Make 和 shasum。

在同一父目录检出 `core`、`action`、`group-chat`、`libs`、`dex`、`periphery` 和 `tools`，初始化子模块并准备 `dex/build/`。这些仓库均为[只读输入](#8-外部输入与本仓库的边界)。

用 `PORT` 或 `ANVIL_PORT` 选择空闲端口，`HOST` 指定监听地址。以下命令在 `anvil/` 中按需执行。

| 任务 | 命令 |
| --- | --- |
| 部署独立链 | `make bootstrap PORT=8555` |
| 复验初始状态 | `make verify PORT=8555` |
| 停止该链，保留产物 | `make stop PORT=8555` |
| 停止该链并清除该端口的运行文件和产物 | `make clean PORT=8555` |

独立链的运行文件、夹具、构建和导出产物保存在 `.anvil/<port>/`。默认链的 PID 和日志保存在 `.anvil/`，其余产物位于 `out/`、`cache/`、`broadcast/` 和 `export/`。

`stop` 和 `clean` 核对 PID、进程启动标识、可执行文件、链 ID 和监听地址后才发送 SIGTERM，最多等待 5 秒。启动或停止失败时先检查保留的 PID 记录和日志，见[故障排查](#14-故障排查)。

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
| 9 | 写入初始数据 | `make seed` | 补充 ETH、铸造空投和成员身份 NFT、质押流动性并取得治理权。见[初始链上状态](#6-初始链上状态) |
| 10 | 导出 | `make export` | 重新检查 nonce 顺序后，为所选端口导出部署 JSON、ABI 和快照 |
| 11 | 验证 | `make verify` | 执行链上 `cast` 断言，并将运行时字节码 Keccak-256 指纹写入本地忽略文件 `$EXPORT_DIR/VERIFIED.md`；失败时返回非零状态 |
| 12 | 定时挖矿 | `anvil_setIntervalMining 9` | 将链切换到 `--block-time 9`，供前端和阶段时钟使用 |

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

**全新链上的地址和区块高度具有确定性。** Bootstrap 使用 automine 和 `--slow`，确保每笔交易恰好占用一个区块，区块编号从 1 开始。两次运行 `make stop && make clean && make bootstrap` 会产生逐字节相同的 `export/deployments/anvil31337_dev.json`（可用 `sha256sum` 验证）。部署完成后链恢复为每 9 秒出一个区块，只有 *bootstrap 后*的活动会改变区块高度。

部署者从 CREATE nonce 0 开始。这里有意不提供“起始 nonce”参数：非零起点属于错误，不是可选配置（见 `params/anvil31337_dev/accounts.params`）。本仓库**不会重新编译** `UniswapV2Factory` / `Router02` / `Pair` 创建字节码，而是读取已发布的 dex 产物，并将其哈希与 `dex/script/deploy/DeployUniswapV2.s.sol` 中的常量（`PAIR_INIT_CODE_HASH`、`FACTORY_CREATION_HASH`、`ROUTER_CREATION_HASH`）核对，因为 Pair 的 init-code 哈希嵌入在 Router 中。`WETH9Configurable` 则由本仓库从 `dex/script/WETH9Configurable.sol` 编译并部署。

---

## 5. 导出内容

默认导出到 `export/`，指定独立端口时导出到 `.anvil/<port>/export/`。[部署清单](export/deployments/anvil31337_dev.json) · [ABI 目录](export/abis/)

```text
export/
├── deployments/anvil31337_dev.json    前端地址簿
├── abis/<Contract>.json               本次部署使用的合约 ABI
├── airdrop/anvil31337_dev.json        含证明的快照（fixtures/airdrop/… 的副本）
└── VERIFIED.md                        本地生成的单次验证报告（Git 忽略）
```

| 清单字段 | 来源与用途 |
| --- | --- |
| `network`、`chainId`、`deployBlock` | 网络名、链 ID 和部署区块 |
| `contracts`、`addresses`、`libraries` | 各合约的地址和部署区块、参数键对应的地址及链接库地址 |
| `deployer`、`params`、`coreParams` | 部署者取自广播回执，参数取自部署时保存的配置 |
| `rpcUrl` | 保留网络配置中的规范地址。连接独立链时使用实际端口 |
| `uniswapV2` | 交易对和路由配置。`feeTo` 从工厂读取，非零时导出告警，验证失败 |
| `airdropDistributor` | 空投状态和快照信息。`snapshotFile` 相对于 Anvil 仓库根目录，前端打包自己的副本 |
| `provenance` | Anvil 与七个兄弟仓的源码版本、各 ABI 和三个 DEX 产物的 SHA-256 |

[导出脚本](script/export.py)核对广播记录，并检查部署和写入初始数据时使用的空投夹具是否一致。旧导出缺少来源记录时，在全新链上重新部署。

### 将非默认端口的部署产物写入默认导出目录

在空闲端口部署时指定 `EXPORT_DIR`，复验时使用同一目录。每次验证都会覆盖本地报告 `VERIFIED.md`。

```bash
EXPORT_DIR="$PWD/export" make bootstrap PORT=9010
EXPORT_DIR="$PWD/export" make verify PORT=9010
jq '.provenance.repos' export/deployments/anvil31337_dev.json
```

先提交源码，再从干净的工作树生成并单独提交导出。核对 `provenance.repos` 时，`commit` 记录提交号，`working-tree` 还记录变更指纹。来源提交可能早于导出提交，见[固定兄弟仓库](#pinned-siblings-opt-in-make-bootstrap-pinned1)。

---

## 6. 初始链上状态

各账户自行签署交易。[初始参数](params/anvil31337_dev/seed.params) · [写入脚本](script/SeedFlow.s.sol)

| 项目 | 默认部署结果 |
|---|---|
| ETH | 五个初始账户各保留至少 100 ETH。账户 #0 在质押前另预留 100 ETH 用于包装、0.5 ETH 支付手续费 |
| 空投 | 第 2 阶段首块（区块 34）开放铸造。账户 #0 至 #4 各铸造 1 亿枚，#5 至 #9 尚可铸造，分发器剩余 5 亿枚 |
| MemberNFT | 账户 #0 依次铸造身份 #1 至 #5。首次铸造销毁 900 枚，后续按未铸造供应量重新计算 |
| 流动性 | 账户 #0 投入 200,000 枚社区代币和 100 WETH，质押 4472.135954999579391818 枚 LP |
| 治理权 | 身份 #1 承诺等待一个阶段，治理权等于其流动性质押份额，可立即推举提案和投票 |

开发版随部署同步首币的[空投快照](#9-空投core-airdropdistributor)。也可在页面导入或粘贴快照 JSON，按链上 Merkle Root 校验证明。

### 链群行动与合伙分账

以下以手动试用端口 **8571** 为例。[前端验收](#前端端到端测试)时统一改用 **8614**。已有部署可跳过 `bootstrap`，已有完整场景只需运行 `scenarios-check`。

```bash
make bootstrap PORT=8571
make scenarios scenarios-chat PORT=8571
make scenarios-check PORT=8571
```

[场景脚本](script/scenarios.py)核对本机进程、端口和链 ID。首次写入要求创世社区有五名成员且尚无提案。账户 #0 继续铸造 Test公共验证者 #6，六个身份共用该钱包，剩余五份空投仍可领取。

场景从第 9 阶段开始。若已到第 9 阶段或更晚，则从下一阶段开始。`.anvil/<port>/export/scenarios.json` 记录起始轮 R（`round`）和六个角色。四个阶段的提案票数比均为 40∶20∶25∶15。

| 阶段 | 操作 |
|---|---|
| R | 创建 #1 社群内容共创、#2 新成员答疑、#3 链群运营服务和 #4 成员体验服务，选举公共验证者 |
| R+1 | 群主 #1 激活两项行动。提供者 #3 给出 200 枚体验额度，行动者 #2 用其中 100 枚加入行动 #1，另用自有 80 枚加入行动 #2 |
| R+2 | 群主为行动 #1 设置合伙人 #4 占 30%、#3 占 15%。行动 #2 未设合伙人。验证者提交两项行动第 R 轮的得分 |
| R+3 | 验证轮进入 R+1，两人比例改为 25%、10%。#3 铸造服务 #3 第 R 轮的合伙激励，#4 两项均待铸造 |

`make scenarios` 写入失败时恢复快照和出块模式，成功后改为[有交易才出块](PHASE.md)。再次运行会核对已有场景。

`make scenarios-chat` 首次写入要求使用交易触发模式，距下一阶段首块至少还有 5 个区块。群主 #1 激活群聊，#1 至 #3 各发一条消息。再次运行只核对前三条消息的发言者和原文。

`make scenarios-check` 在同一区块只读复算第 R 轮的服务激励、封顶前后预算和合伙分账，逐项核对链上金额与铸造状态。计算规则见[链群服务](https://github.com/LOVE20BSC/action/blob/main/docs/specs/06-group-service-executor.md#四类角色如何分配)。

---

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

本地快照含 10 个测试账户，每个账户占 `1e17` 份，合计 `1e18` 份。创世 Merkle Root、开放轮次和快照 URI 由 [Core 参数](params/anvil31337_dev/core.params)指定。首币的 URI 在部署时固定。

- [夹具生成器](script/gen_airdrop_fixture.py)检查地址重复、份额分配和每条证明。大整数以十进制字符串保存。
- [部署脚本](script/DeployLocal.s.sol)核对快照的 Merkle Root 和总份额。使用已有快照时需另行核对账户、份额明细和证明。
- [初始数据](#6-初始链上状态)写入前，脚本推进到开放轮次。铸造条件、计算方式和子币配置见 [Core 空投规格](https://love20bsc.github.io/core/specs/09-airdrop-distributor.html)。

---

## 10. 验证

[`make verify`](script/verify.sh) 对照部署清单检查 34 个合约和 5 个链接库的运行时代码，并核对地址绑定、配置、成员身份、余额、交易对储备和空投状态。任一检查失败时返回非零状态。

`$EXPORT_DIR/VERIFIED.md` 记录端口、复现模式、区块高度、检查结果和链上运行时代码的 Keccak-256 指纹。与本地构建产物比对时需另算本地指纹。

### 前端端到端测试

按[场景步骤](#链群行动与合伙分账)准备独立链后，保持节点运行，交给测试套件独占。同步导出、运行 Playwright 和查看结果见[客户端验收说明](https://github.com/LOVE20BSC/interface-dev/blob/main/README.md#独立验收链)。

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
# 然后执行：cast rpc anvil_setIntervalMining 9 --rpc-url http://127.0.0.1:8545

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

重新部署后，按[场景步骤](#链群行动与合伙分账)写入试用或验收数据，再同步导出。

---

## 12. 已知边界

1. **没有从真实销毁记录生成的快照。** 本地链没有部署 `Burn`，因此空投快照使用合成数据（10 个 Anvil 账户、均分份额、非零的虚构来源信息）。快照结构和哈希与规范生成器完全一致，所以空投铸造界面仍可进行真实链上测试。
2. **旧导出需要重新部署，才能提供创世快照 URI。** URI 现在是构造参数，已有 URI 为空的合约不能更新。匹配的前端内置快照仍可使用。新导出也包含供前端同步使用的公开 `coreParams`。
3. **地址确定性只适用于全新链。** 主合约按 Anvil 账户 #0 的部署顺序创建。GroupMemberRelation 由 GroupJoin 创建，两者的部署区块相同。`make bootstrap` 会断言链全新（区块 0、nonce 0、没有 Multicall3），并拒绝复用链，因此干净部署可以复现。手动在已使用的链上重新运行 `make deploy` 会产生新地址，`export.py` 会拒绝导出此类部署，前端也只通过 `pnpm sync:anvil` 消费导出。
4. **每次部署的 `make seed` 只能运行一次。** 在同一部署上运行两次，会因“夹具条目不可铸造”（首次运行已消耗份额）或 MemberNFT 名称重复而回滚。需要新初始数据时，重新运行 `make deploy && make seed` 部署一套新合约。
5. **阶段时长按区块计算。** Core 治理轮编号与阶段编号相同。初始 `PHASE_ORIGIN_PHASE_BLOCKS=33`、每 9 秒出一块时，每阶段 297 秒，目标为 300 秒。校准可改变后续阶段长度，实际边界以链上记录为准。链停止出块时阶段也停止推进。[Phase 规格](https://github.com/LOVE20BSC/core/blob/main/docs/specs/03-phase.md)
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
| `cannot verify this repo's Anvil on 127.0.0.1:8614 using .anvil/8614/anvil.pid` | 用 `lsof -nP -iTCP:8614` 核对监听进程与 PID 记录。端口空闲时，按[前端端到端测试](#前端端到端测试)准备验收链。 |

## 15. 致谢

部署输入来自[兄弟仓库](#8-外部输入与本仓库的边界)。空投使用 Core 的 [AirdropDistributor 与快照](#9-空投core-airdropdistributor)。Multicall3 部署交易由 `mds1/multicall` 上游预签名。UniswapV2 使用 `dex/build` 中的 `Uniswap/v2-core` + `v2-periphery` 产物。
