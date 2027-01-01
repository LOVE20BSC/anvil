#!/usr/bin/env python3
"""Operate Phase and the miner of an explicitly selected local Anvil test chain."""

import argparse
import fcntl
import http.client
import json
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from export import param_uint, parse_params_file

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "anvil31337_dev"
PRECISION = 10**18


def run(*args):
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout


def default_block_time():
    params = parse_params_file(ROOT / "params" / PROFILE / "network.params")
    return param_uint(params, "ANVIL_BLOCK_TIME")


class PhaseChain:
    def __init__(self, port):
        if not re.fullmatch(r"[1-9][0-9]{0,4}", str(port)) or int(port) > 65535 or int(port) == 8545:
            raise ValueError("请显式指定独立测试端口 PORT（1–65535，排除 8545）")
        self.port = int(port)
        self.rpc_url = f"http://127.0.0.1:{self.port}"
        run("bash", "script/local.sh", "check-owner", str(self.port))
        self.runtime = ROOT / ".anvil" / str(self.port)
        self.export_dir = self.runtime / "export"
        path = self.export_dir / "deployments" / f"{PROFILE}.json"
        self.deployment = json.loads(path.read_text())
        self.phase_address = self.deployment["addresses"]["PHASE_ADDRESS"]
        if self.deployment["chainId"] != 31337 or int(self.rpc("eth_chainId"), 16) != 31337:
            raise RuntimeError("部署文件和节点的链 ID 必须均为 31337")
        if self.rpc("eth_getCode", self.phase_address, "latest") == "0x":
            raise RuntimeError(f"{self.rpc_url} 缺少 Phase 合约，请检查所选端口的部署")

    @contextmanager
    def lock(self):
        with (self.runtime / "anvil.pid").open() as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(f"端口 {self.port} 另有控制命令正在运行") from exc
            yield

    def rpc(self, method, *params):
        body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1})
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            connection.request("POST", "/", body, {"Content-Type": "application/json"})
            reply = json.load(connection.getresponse())
        finally:
            connection.close()
        if "error" in reply:
            raise RuntimeError(f"{method}: {reply['error']}")
        return reply["result"]

    def call(self, signature, *args, block="latest"):
        """Read Phase's uint256 and uint256[] outputs at a fixed block."""
        values = json.loads(run(
            "cast", "call", self.phase_address, signature, *map(str, args),
            "--block", str(block), "--json", "--rpc-url", self.rpc_url,
        ))
        decoded = [list(map(int, v)) if isinstance(v, list) else int(v) for v in values]
        return decoded[0] if len(decoded) == 1 else decoded

    def head(self):
        block = self.rpc("eth_getBlockByNumber", "latest", False)
        return int(block["number"], 16), int(block["timestamp"], 16)

    def mode(self):
        interval = self.rpc("anvil_getIntervalMining")
        if interval:
            return "interval", interval
        return ("auto" if self.rpc("anvil_getAutomine") else "manual"), None

    def pause(self):
        # On Anvil 1.8.1 setAutomine(false) alone leaves interval mining active.
        self.rpc("anvil_setIntervalMining", 0)
        self.rpc("anvil_setAutomine", False)
        if self.mode() != ("manual", None):
            raise RuntimeError("节点未切换到手动出块")

    def auto(self):
        self.rpc("anvil_setIntervalMining", 0)
        self.rpc("anvil_setAutomine", True)
        if self.mode() != ("auto", None):
            raise RuntimeError("节点未切换到交易触发出块")

    def speed(self, seconds):
        if seconds < 1:
            raise ValueError("定时出块间隔须为正整数秒")
        self.rpc("anvil_setIntervalMining", seconds)
        if self.mode() != ("interval", seconds):
            raise RuntimeError("定时出块间隔未生效")

    def phase_info(self, number, block):
        return self.call("phaseInfo(uint256)(uint256,uint256)", number, block=block)

    def observations(self, height, offset=0, limit=10):
        blocks, times, total = self.call(
            "observations(uint256,uint256,bool)(uint256[],uint256[],uint256)",
            offset, limit, "true", block=height,
        )
        return [{"block": b, "timestamp": t} for b, t in zip(blocks, times)], total

    def last_sync(self, status):
        """Explain the latest on-chain result, even when its reference is outside the first page."""
        phase = status["lastSyncPhase"]
        if not phase:
            return None
        height = status["block"]
        _, length = self.phase_info(phase, height)
        _, next_length = self.phase_info(phase + 1, height)
        records = status["observations"]
        latest = records[0]
        result = {**latest, "phase": phase, "phaseBlocks": length, "nextPhaseBlocks": next_length}
        offset = 0
        while records:
            for record in records:
                elapsed = latest["block"] - record["block"]
                if elapsed <= length:
                    continue
                seconds = latest["timestamp"] - record["timestamp"]
                result.update(reference=record, elapsedBlocks=elapsed, elapsedSeconds=seconds)
                if seconds:
                    observed = elapsed * status["targetSeconds"] // seconds
                    result["observed"] = observed
                    result["deviation"] = str(abs(observed - length) * PRECISION // length)
                return result
            offset += len(records)
            if offset >= status["observationCount"]:
                break
            records, _ = self.observations(height, offset)
        return result

    def status(self):
        height, timestamp = self.head()
        mode, interval = self.mode()
        phase = self.call("currentPhase()(uint256)", block=height)
        start, length = self.phase_info(phase, height) if phase else (None, None)
        target, next_length = self.phase_info(phase + 1, height)
        last_sync = self.call("lastSyncPhase()(uint256)", block=height)
        recent, total = self.observations(height)
        state = {
            "rpcUrl": self.rpc_url, "phaseAddress": self.phase_address,
            "block": height, "timestamp": timestamp, "phase": phase,
            "startBlock": start, "phaseBlocks": length,
            "nextStartBlock": target, "nextPhaseBlocks": next_length,
            "remainingBlocks": target - height,
            "mode": mode, "intervalSeconds": interval,
            "etaSeconds": (target - height) * interval if interval else None,
            "targetSeconds": self.call("TARGET_SECONDS()(uint256)", block=height),
            "adjustThreshold": str(self.call("ADJUST_THRESHOLD()(uint256)", block=height)),
            "lastSyncPhase": last_sync, "synced": phase > 0 and phase == last_sync,
            "observationCount": total, "observations": recent,
        }
        state["lastSync"] = self.last_sync(state)
        return state

    def _mine(self, head, count, seconds):
        height, timestamp = head
        if count < 1 or seconds < 0:
            raise ValueError("区块数须为正整数，每块秒数须为非负整数")
        # anvil_mine alone includes time spent paused in the first block.
        self.rpc("evm_setNextBlockTimestamp", timestamp + seconds)
        self.rpc("anvil_mine", hex(count), hex(seconds))
        if self.head() != (height + count, timestamp + count * seconds):
            raise RuntimeError("实际出块高度或时间戳与目标不符，请检查并发操作和当前状态")

    def mine(self, count, seconds=1):
        self.pause()
        self._mine(self.head(), count, seconds)

    def next(self, seconds=1):
        self.pause()
        head = self.head()
        phase = self.call("currentPhase()(uint256)", block=head[0])
        target, _ = self.phase_info(phase + 1, head[0])
        self._mine(head, target - head[0], seconds)
        if self.call("currentPhase()(uint256)", block=target) != phase + 1:
            raise RuntimeError(f"区块 {target} 未进入预期阶段 {phase + 1}")

    def _sync(self, seconds):
        head = self.head()
        target = head[0] + 1  # sync itself is a transaction and consumes one block.
        phase = self.call("phaseAtBlock(uint256)(uint256)", target, block=head[0])
        if not phase:
            raise RuntimeError("同步交易入块时阶段尚未开始，请先执行 next")
        if phase == self.call("lastSyncPhase()(uint256)", block=head[0]):
            raise RuntimeError(f"第 {phase} 阶段已有同步记录，请先执行 next 或使用 sample")
        tx = self.rpc("eth_sendTransaction", {
            "from": self.deployment["deployer"], "to": self.phase_address,
            "data": run("cast", "sig", "sync()").strip(), "gas": hex(1_000_000),
        })
        self._mine(head, 1, seconds)
        receipt = self.rpc("eth_getTransactionReceipt", tx)
        if not receipt or receipt["status"] != "0x1" or int(receipt["blockNumber"], 16) != target:
            raise RuntimeError(f"sync 交易未在区块 {target} 成功执行，请检查回执 {tx}")
        event = run("cast", "keccak", "PhaseSynchronized(uint256,uint256,uint256)").strip()
        if not any(
            log["address"].lower() == self.phase_address.lower()
            and log["topics"] == [event, f"0x{phase:064x}"]
            for log in receipt["logs"]
        ):
            raise RuntimeError(f"交易 {tx} 未产生预期的 PhaseSynchronized 事件，请检查同步记录")
        return tx

    def sync(self, seconds=1, sample=False):
        if seconds < 0 or (sample and seconds == 0):
            raise ValueError("校准实验需要正整数秒，手动同步可用 0 秒")
        self.pause()
        if any(int(n, 16) for n in self.rpc("txpool_status").values()):
            raise RuntimeError("存在待处理交易，请先手动出块并检查交易池，再进行同步实验")
        transactions = []
        if sample:
            state = self.status()
            # Start with a fresh baseline unless the head itself is already a sync.
            if not state["synced"] or state["lastSync"]["block"] != state["block"]:
                if (state["synced"] or state["phase"] == 0) and state["remainingBlocks"] > 1:
                    self._mine(self.head(), state["remainingBlocks"] - 1, seconds)
                transactions.append(self._sync(seconds))
                state = self.status()

            # The baseline may have changed the next length. Its first eligible successor
            # must lie outside this phase AND strictly more than that many blocks later.
            baseline = state["lastSync"]["block"]
            target = max(state["nextStartBlock"], baseline + state["nextPhaseBlocks"] + 1)
            self._mine(self.head(), target - baseline - 1, seconds)
        transactions.append(self._sync(seconds))
        result = self.status()
        result["syncTransactions"] = transactions
        if sample:
            sync = result["lastSync"]
            if sync.get("reference", {}).get("block") != baseline or sync["block"] != target:
                raise RuntimeError("校准观测与目标不符，请核对链上同步记录")
            expected = sync["phaseBlocks"]
            if int(sync["deviation"]) > int(result["adjustThreshold"]):
                expected = max(1, sync["observed"])
            if sync["nextPhaseBlocks"] != expected or sync["elapsedSeconds"] != (target - baseline) * seconds:
                raise RuntimeError("链上阶段长度或观测时间与本次实验不符")
        return result


def print_status(state):
    interval = state["intervalSeconds"]
    mode = {"manual": "手动出块", "auto": "收到交易时出块", "interval": f"定时 {interval} 秒/块"}
    print(f"{state['rpcUrl']}  区块 {state['block']}  时间戳 {state['timestamp']}  {mode[state['mode']]}")
    phase = state["phase"]
    if phase:
        print(f"当前阶段 {phase}  [{state['startBlock']}, {state['nextStartBlock']})  共 {state['phaseBlocks']} 块")
    else:
        print("阶段尚未开始")
    eta = f"约 {state['etaSeconds']} 秒" if interval else "到达时间取决于出块操作"
    print(f"下一阶段 {phase+1} 从区块 {state['nextStartBlock']} 开始，预计 {state['nextPhaseBlocks']} 块，"
          f"还需 {state['remainingBlocks']} 块（{eta}）")
    threshold = int(state["adjustThreshold"]) / PRECISION
    print(f"目标 {state['targetSeconds']} 秒  调整阈值 > {threshold:.2%}")
    print(f"观测 {state['observationCount']} 次  本阶段{'已' if state['synced'] else '未'}同步")
    sync = state["lastSync"]
    if sync:
        print(f"最近同步阶段 {sync['phase']}  区块 {sync['block']}  "
              f"当前 → 下一阶段 {sync['phaseBlocks']} → {sync['nextPhaseBlocks']} 块")
        if "reference" not in sync:
            print("尚无区块差严格超过阶段长度的历史观测")
        elif not sync["elapsedSeconds"]:
            print("观测时间差为 0，跳过校准")
        else:
            deviation = int(sync["deviation"]) / PRECISION
            print(f"参照区块 {sync['reference']['block']}  间隔 {sync['elapsedBlocks']} 块 / "
                  f"{sync['elapsedSeconds']} 秒  推算 {sync['observed']} 块  偏差 {deviation:.2%}")
    if state["remainingBlocks"] == 1:
        print("下一笔交易将在下一阶段入块")
    for tx in state.get("syncTransactions", []):
        print(f"sync 交易 {tx}")


def main():
    parser = argparse.ArgumentParser(description="控制本机独立 Anvil 测试链的出块和阶段")
    parser.add_argument("--port", required=True, help="已 bootstrap 的本机测试端口，排除 8545")
    parser.add_argument("--json", action="store_true", help="返回链上状态和最近十条同步观测的 JSON")
    commands = parser.add_subparsers(dest="action", required=True)
    for action, description in {
        "status": "查询当前阶段与校准记录", "pause": "暂停所有自动出块",
        "auto": "收到交易才出块", "resume": "恢复配置的默认出块间隔",
    }.items():
        commands.add_parser(action, help=description)
    speed = commands.add_parser("speed", help="设置定时出块间隔")
    speed.add_argument("seconds", type=int, help="正整数秒")
    for action, description in {
        "mine": "手动挖指定块数", "next": "停在下阶段首块",
        "sync": "发送真实 Phase.sync 交易", "sample": "用两次观测实测指定速度下的校准结果",
    }.items():
        sub = commands.add_parser(action, help=description)
        if action == "mine":
            sub.add_argument("count", type=int, nargs="?", default=1)
        sub.add_argument("--seconds", type=int, default=1, help="每块推进的链上秒数，默认 1")
    args = parser.parse_args()
    if getattr(args, "count", 1) < 1 or getattr(args, "seconds", 1) < 0:
        parser.error("区块数须为正整数，每块秒数须为非负整数")
    chain = PhaseChain(args.port)
    if args.action == "status":
        state = chain.status()
    else:
        with chain.lock():
            if args.action in ("sync", "sample"):
                state = chain.sync(args.seconds, sample=args.action == "sample")
            else:
                if args.action == "pause":
                    chain.pause()
                elif args.action == "auto":
                    chain.auto()
                elif args.action == "resume":
                    chain.speed(default_block_time())
                elif args.action == "speed":
                    chain.speed(args.seconds)
                elif args.action == "mine":
                    chain.mine(args.count, args.seconds)
                elif args.action == "next":
                    chain.next(args.seconds)
                state = chain.status()
    if args.json:
        print(json.dumps(state, ensure_ascii=False))
    else:
        print_status(state)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired, KeyError) as exc:
        sys.exit(f"phase: {exc}")
