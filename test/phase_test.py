"""Offline guards plus opt-in, snapshot-scoped checks on a bootstrapped test chain."""

import argparse
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "script"))
from phase import PhaseChain


class PhaseTest(unittest.TestCase):
    port = None

    def test_invalid_or_protected_ports_fail_before_loading_or_rpc(self):
        with patch("phase.run") as run, patch.object(PhaseChain, "rpc") as rpc:
            for port in (None, "", "-1", 0, 8545, "08545", "8545 ", "8572/", 65536):
                with self.subTest(port=port), self.assertRaises(ValueError):
                    PhaseChain(port)
            run.assert_not_called()
            rpc.assert_not_called()

    def test_last_sync_uses_strict_gap_and_searches_past_first_page(self):
        chain = Mock()
        chain.phase_info.return_value = (1, 120)
        chain.observations.return_value = ([{"block": 79, "timestamp": 0}], 3)
        state = {
            "block": 201, "lastSyncPhase": 5, "targetSeconds": 120, "observationCount": 3,
            "observations": [{"block": 200, "timestamp": 242}, {"block": 80, "timestamp": 1}],
        }
        result = PhaseChain.last_sync(chain, state)
        chain.observations.assert_called_once_with(201, 2)
        self.assertEqual(result["observed"], 60)
        self.assertEqual(result["reference"]["block"], 79)

    def test_live_control(self):
        if self.port is None:
            self.skipTest("pass --port with a dedicated, already bootstrapped test chain")
        chain = PhaseChain(self.port)
        with chain.lock():
            original, interval = chain.mode()
            chain.pause()
            snapshot = chain.rpc("evm_snapshot")
            try:
                self.check_miner(chain)
                self.check_calibration(chain)
            finally:
                chain.pause()
                self.assertTrue(chain.rpc("evm_revert", snapshot))
                if interval:
                    chain.speed(interval)
                elif original == "auto":
                    chain.auto()

    def check_miner(self, chain):
        chain.speed(2)
        before = chain.head()[0]
        time.sleep(2.2)
        chain.pause()
        self.assertGreater(chain.head()[0], before)
        before = chain.head()[0]
        time.sleep(2.2)
        self.assertEqual(chain.head()[0], before)
        address = chain.deployment["deployer"]
        tx = chain.rpc("eth_sendTransaction", {"from": address, "to": address, "value": "0x0"})
        self.assertIsNone(chain.rpc("eth_getTransactionReceipt", tx))
        chain.mine(1)
        self.assertEqual(chain.rpc("eth_getTransactionReceipt", tx)["status"], "0x1")
        chain.auto()
        tx = chain.rpc("eth_sendTransaction", {"from": address, "to": address, "value": "0x0"})
        for _ in range(20):
            if chain.rpc("eth_getTransactionReceipt", tx):
                break
            time.sleep(0.05)
        self.assertEqual(chain.head()[0], before + 2)
        chain.pause()

    def check_calibration(self, chain):
        state = chain.status()
        if state["remainingBlocks"] > 1:
            chain.mine(state["remainingBlocks"] - 1)
        chain.next()
        self.assertEqual(chain.head()[0], state["nextStartBlock"])
        self.assertEqual(chain.mode(), ("manual", None))
        target = state["targetSeconds"]
        for seconds in (2, 1, 3, target + 1):
            expected = max(1, target // seconds)
            state = chain.sync(seconds, sample=True)
            self.assertEqual(state["nextPhaseBlocks"], expected)
            self.assertGreater(state["lastSync"]["elapsedBlocks"], state["phaseBlocks"])
        chain.next()
        self.assertEqual(chain.status()["remainingBlocks"], 1)
        before = chain.head()[0]
        chain.next()
        self.assertEqual(chain.head()[0], before + 1)
        # A sync from the only block of a phase is recorded in its successor.
        state = chain.sync(0)
        self.assertEqual(state["lastSyncPhase"], state["phase"])
        self.assertEqual(state["block"], before + 2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port")
    args, rest = parser.parse_known_args()
    PhaseTest.port = args.port
    unittest.main(argv=[sys.argv[0], *rest])
