#!/usr/bin/env python3
"""Regression checks for the Anvil deployment and export composition.

The real end-to-end check remains `make bootstrap` plus `make verify` on a fresh isolated chain.
These tests pin the source-level contract: create ordering, Core and GroupAction bindings, exported
address keys, and the GroupActionMainManager / GroupActionGovManager ABIs that share the
IGroupActionChatManager surface. They never start a chain or write exported artifacts.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import signal
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
DEPLOY_SOURCE = ROOT / "script" / "DeployLocal.s.sol"
VERIFY_SOURCE = ROOT / "script" / "verify.sh"
RUNTIME_CODE_SOURCE = ROOT / "script" / "lib" / "runtime-code.sh"
EXPORT_SOURCE = ROOT / "script" / "export.py"
DEPLOYMENT_EXPORT_SOURCE = ROOT / "export" / "deployments" / "anvil31337_dev.json"
SIBLINGS_PREFIX = ".siblings-pinned" if os.environ.get("PINNED") == "1" else ".siblings"
BUILD_OUT = ROOT / os.environ.get("FOUNDRY_OUT", "out")
CORE_CALLBACK_INTERFACE = (
    ROOT / SIBLINGS_PREFIX / "core" / "src" / "interfaces" / "IProposalExecutor.sol"
)
ACTION_EXECUTOR_INTERFACE = (
    ROOT / SIBLINGS_PREFIX / "action" / "src" / "interfaces" / "IActionExecutor.sol"
)
GROUP_ACTION_MAIN_MANAGER_SOURCE = (
    ROOT / SIBLINGS_PREFIX / "group-chat" / "src" / "managers" / "GroupActionMainManager.sol"
)
GROUP_ACTION_GOV_MANAGER_SOURCE = (
    ROOT / SIBLINGS_PREFIX / "group-chat" / "src" / "managers" / "GroupActionGovManager.sol"
)
GROUP_ACTION_CHAT_MANAGER_INTERFACE = (
    ROOT / SIBLINGS_PREFIX / "group-chat" / "src" / "interfaces" / "managers" / "IGroupActionChatManager.sol"
)
MANAGER_BASE_INTERFACE = (
    ROOT / SIBLINGS_PREFIX / "group-chat" / "src" / "interfaces" / "managers" / "IManagerBase.sol"
)

EXPECTED_CALLBACK_SELECTORS = {
    "onProposalCreated(address,uint256,bytes)": "0x6426a9bf",
    "onProposalSubmitted(address,uint256,uint256,uint256,bytes)": "0x2f86e899",
    "onProposalVoted(address,uint256,uint256,uint256,uint256,bytes)": "0xed08ecde",
}

EXPECTED_LINKED_LIBRARIES = {
    "GroupJoinStorage",
    "GroupActionRewards",
    "GroupActionVerify",
    "GroupServiceMemberRewards",
    "GroupServicePartners",
}

EXPECTED_ADDRESS_KEYS = {
    "WETH_ADDRESS",
    "UNISWAP_V2_FACTORY_ADDRESS",
    "UNISWAP_V2_ROUTER02_ADDRESS",
    "UNISWAP_V2_PAIR_ADDRESS",
    "MULTICALL3_ADDRESS",
    "AIRDROP_DISTRIBUTOR_ADDRESS",
    "LOVE20_TOKEN_ADDRESS",
    "PHASE_ADDRESS",
    "LAUNCH_ADDRESS",
    "MEMBER_NFT_ADDRESS",
    "STAKE_ADDRESS",
    "SUBMIT_ADDRESS",
    "VOTE_ADDRESS",
    "MINT_ADDRESS",
    "LP_EXECUTOR_ADDRESS",
    "GROUP_MANAGER_ADDRESS",
    "GROUP_MEMBER_RELATION_ADDRESS",
    "GROUP_JOIN_ADDRESS",
    "GROUP_ACTION_EXECUTOR_ADDRESS",
    "GROUP_SERVICE_EXECUTOR_ADDRESS",
    "GROUP_ADMIN_ADDRESS",
    "GROUP_CHAT_ADDRESS",
    "GROUP_CHAT_BAN_LIST_ADDRESS",
    "ADMIN_BAN_SOURCE_ADDRESS",
    "GOV_VOTED_BAN_SOURCE_ADDRESS",
    "GROUP_MEMBER_ADDRESS",
    "GROUP_MEMBER_SCOPE_ADDRESS",
    "GROUP_JOIN_SCOPE_SOURCE_ADDRESS",
    "TOKEN_MAIN_MANAGER_ADDRESS",
    "TOKEN_GOV_MANAGER_ADDRESS",
    "GROUP_ACTION_MAIN_MANAGER_ADDRESS",
    "GROUP_ACTION_GOV_MANAGER_ADDRESS",
    "BATCH_TRANSFER_ADDRESS",
    "HUB_ADDRESS",
}

EXPECTED_CONTRACTS = {
    "WETH9": ("WETH_ADDRESS", "uniswap"),
    "UniswapV2Factory": ("UNISWAP_V2_FACTORY_ADDRESS", "uniswap"),
    "UniswapV2Router02": ("UNISWAP_V2_ROUTER02_ADDRESS", "uniswap"),
    "UniswapV2Pair": ("UNISWAP_V2_PAIR_ADDRESS", "uniswap"),
    "Multicall3": ("MULTICALL3_ADDRESS", "infra"),
    "AirdropDistributor": ("AIRDROP_DISTRIBUTOR_ADDRESS", "core"),
    "LOVE20Token": ("LOVE20_TOKEN_ADDRESS", "core"),
    "Phase": ("PHASE_ADDRESS", "core"),
    "Launch": ("LAUNCH_ADDRESS", "core"),
    "MemberNFT": ("MEMBER_NFT_ADDRESS", "core"),
    "Stake": ("STAKE_ADDRESS", "core"),
    "Submit": ("SUBMIT_ADDRESS", "core"),
    "Vote": ("VOTE_ADDRESS", "core"),
    "Mint": ("MINT_ADDRESS", "core"),
    "LpExecutor": ("LP_EXECUTOR_ADDRESS", "action"),
    "GroupManager": ("GROUP_MANAGER_ADDRESS", "action"),
    "GroupMemberRelation": ("GROUP_MEMBER_RELATION_ADDRESS", "action"),
    "GroupJoin": ("GROUP_JOIN_ADDRESS", "action"),
    "GroupActionExecutor": ("GROUP_ACTION_EXECUTOR_ADDRESS", "action"),
    "GroupServiceExecutor": ("GROUP_SERVICE_EXECUTOR_ADDRESS", "action"),
    "GroupAdmin": ("GROUP_ADMIN_ADDRESS", "group-chat"),
    "GroupChat": ("GROUP_CHAT_ADDRESS", "group-chat"),
    "GroupChatBanList": ("GROUP_CHAT_BAN_LIST_ADDRESS", "group-chat"),
    "AdminBanSource": ("ADMIN_BAN_SOURCE_ADDRESS", "group-chat"),
    "GovVotedBanSource": ("GOV_VOTED_BAN_SOURCE_ADDRESS", "group-chat"),
    "GroupMember": ("GROUP_MEMBER_ADDRESS", "group-chat"),
    "GroupMemberScopeSource": ("GROUP_MEMBER_SCOPE_ADDRESS", "group-chat"),
    "GroupJoinScopeSource": ("GROUP_JOIN_SCOPE_SOURCE_ADDRESS", "group-chat"),
    "TokenMainManager": ("TOKEN_MAIN_MANAGER_ADDRESS", "group-chat"),
    "TokenGovManager": ("TOKEN_GOV_MANAGER_ADDRESS", "group-chat"),
    "GroupActionMainManager": ("GROUP_ACTION_MAIN_MANAGER_ADDRESS", "group-chat"),
    "GroupActionGovManager": ("GROUP_ACTION_GOV_MANAGER_ADDRESS", "group-chat"),
    "BatchTransfer": ("BATCH_TRANSFER_ADDRESS", "tools"),
    "LOVE20Hub": ("HUB_ADDRESS", "periphery"),
}


def load_export_module():
    spec = importlib.util.spec_from_file_location("anvil_export", EXPORT_SOURCE)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot import {EXPORT_SOURCE}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def function_signature(source: str, name: str) -> str:
    match = re.search(rf"\bfunction\s+{name}\s*\((.*?)\)\s*external\b", source, re.DOTALL)
    if match is None:
        raise AssertionError(f"missing external function {name}")
    parameter_types = []
    for parameter in match.group(1).split(","):
        words = parameter.split()
        if len(words) < 2:
            raise AssertionError(f"cannot parse parameter {parameter!r} of {name}")
        parameter_types.append(words[0])
    return f"{name}({','.join(parameter_types)})"


def constructor_parameter_types(source: str) -> list[str]:
    match = re.search(r"constructor\s*\((.*?)\)\s*GroupActionChatManagerBase\s*\(", source, re.DOTALL)
    if match is None:
        raise AssertionError("missing GroupAction action manager constructor")
    return [parameter.split()[0] for parameter in match.group(1).split(",")]


def executor_link_targets(executor: str) -> dict[str, set[str]]:
    artifact = BUILD_OUT / f"{executor}.sol" / f"{executor}.json"
    if not artifact.is_file():
        raise AssertionError(f"missing {artifact}; run `forge build --force --deny warnings` first")
    references = json.loads(artifact.read_text())["bytecode"]["linkReferences"]
    if not references:
        raise AssertionError(
            f"{artifact} has empty linkReferences: out/ holds the *linked* artifact left by a "
            "deployment (FOUNDRY_LIBRARIES). Rebuild unlinked first: `make test`, or "
            "`forge build --force --deny warnings`."
        )
    targets: dict[str, set[str]] = {}
    action_prefix = f"{SIBLINGS_PREFIX}/action/"
    for source, contracts in references.items():
        if not source.startswith(action_prefix):
            raise AssertionError(f"{executor} links outside Action: {source}")
        for contract in contracts:
            targets.setdefault(contract, set()).add(source)
    return targets


class DeployScriptsTest(unittest.TestCase):
    def test_deploy_local_writes_the_exact_34_address_keys(self):
        source = DEPLOY_SOURCE.read_text()
        actual = set(re.findall(r'vm\.serializeAddress\(out,\s*"([A-Z0-9_]+)"', source))
        self.assertEqual(actual, EXPECTED_ADDRESS_KEYS)
        self.assertEqual(len(actual), 34)

    def test_export_contract_mapping_is_exact(self):
        module = load_export_module()
        self.assertEqual(module.CONTRACTS, EXPECTED_CONTRACTS)
        self.assertEqual(len(module.CONTRACTS), 34)
        self.assertEqual(set(module.LINKED_LIBRARIES), EXPECTED_LINKED_LIBRARIES)
        self.assertEqual(len(module.LINKED_LIBRARIES), 5)
        self.assertEqual(
            {key for key, _ in module.CONTRACTS.values()},
            EXPECTED_ADDRESS_KEYS,
        )

    def test_export_code_bindings_accept_the_normal_deployment_schema(self):
        result = subprocess.run(
            [
                sys.executable,
                str(EXPORT_SOURCE),
                "--code-bindings",
                str(DEPLOYMENT_EXPORT_SOURCE),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [line.split("\t", 1) for line in result.stdout.splitlines()]
        module = load_export_module()
        expected_names = [*module.CONTRACTS, *module.LINKED_LIBRARIES]
        self.assertEqual([name for name, _ in rows], expected_names)
        self.assertEqual(len(rows), 39)
        self.assertEqual(len({address.lower() for _, address in rows}), 39)

        deployment = json.loads(DEPLOYMENT_EXPORT_SOURCE.read_text())
        self.assertEqual(
            deployment["contracts"]["GroupMemberRelation"]["blockNumber"],
            deployment["contracts"]["GroupJoin"]["blockNumber"],
        )
        for name, address in rows:
            if name in module.CONTRACTS:
                key = module.CONTRACTS[name][0]
            else:
                key = module.library_address_key(name)
                self.assertEqual(
                    address.lower(),
                    deployment["libraries"][name].lower(),
                )
            self.assertEqual(
                address.lower(),
                deployment["addresses"][key].lower(),
            )
            self.assertEqual(
                address.lower(),
                deployment["contracts"][name]["address"].lower(),
            )

    def test_export_abi_sources_use_the_new_managers(self):
        module = load_export_module()
        self.assertIn("GroupActionMainManager", module.ABI_SOURCES)
        self.assertIn("GroupActionGovManager", module.ABI_SOURCES)
        self.assertNotIn("GroupActionChatManager", module.ABI_SOURCES)
        self.assertNotIn("Action" + "Target", module.ABI_SOURCES)
        self.assertIn("GroupJoin", module.ABI_SOURCES)
        chat_permissions = {
            "GroupAdmin", "GroupMember", "GroupChatBanList", "AdminBanSource", "GovVotedBanSource",
            "GroupMemberScopeSource", "GroupJoinScopeSource", "TokenMainManager", "TokenGovManager",
        }
        self.assertFalse(chat_permissions.difference(module.ABI_SOURCES))
        self.assertEqual(len(module.ABI_SOURCES), 34)

    def test_executor_creation_order_and_constructor_inputs(self):
        source = DEPLOY_SOURCE.read_text()
        required = (
            "new LpExecutor(deployed.mint)",
            "new GroupManager(deployed.mint)",
            "new GroupJoin(deployed.groupManager)",
            "GroupJoin(deployed.groupJoin).GROUP_MEMBER_RELATION_ADDRESS()",
            "new GroupActionExecutor(deployed.mint, deployed.groupJoin)",
            "new GroupServiceExecutor(deployed.groupActionExecutor)",
        )
        positions = []
        for expression in required:
            self.assertIn(expression, source)
            positions.append(source.index(expression))
        self.assertEqual(positions, sorted(positions))
        self.assertLess(max(positions), source.index("new GroupAdmin"))

        for manager_name in ("GroupActionMainManager", "GroupActionGovManager"):
            manager = re.search(
                rf"new {manager_name}\((.*?)\)\s*\)\s*;",
                source,
                re.DOTALL,
            )
            self.assertIsNotNone(manager, manager_name)
            self.assertEqual(
                re.findall(
                    r"deployed\.(?:groupChat|govVotedBanSource)"
                    r"|params\.(?:beforePostPlugin|afterPostPlugin|actionRecentRounds)",
                    manager.group(1),
                ),
                [
                    "deployed.groupChat",
                    "deployed.govVotedBanSource",
                    "params.beforePostPlugin",
                    "params.afterPostPlugin",
                    "params.actionRecentRounds",
                ],
            )
        for manager_name in ("TokenMainManager", "TokenGovManager"):
            constructor = re.search(
                rf"new {manager_name}\((.*?)\)\s*\)\s*;",
                source,
                re.DOTALL,
            )
            self.assertIsNotNone(constructor)
            self.assertEqual(
                re.findall(
                    r"deployed\.(?:groupChat|govVotedBanSource|vote)"
                    r"|params\.(?:beforePostPlugin|afterPostPlugin)",
                    constructor.group(1),
                ),
                [
                    "deployed.groupChat",
                    "deployed.govVotedBanSource",
                    "params.beforePostPlugin",
                    "params.afterPostPlugin",
                ],
            )

    def test_core_callbacks_and_action_executor_interface_have_pinned_selectors(self):
        core_source = CORE_CALLBACK_INTERFACE.read_text()
        action_source = ACTION_EXECUTOR_INTERFACE.read_text()
        self.assertRegex(action_source, r"interface IActionExecutor\s+is\s+[^{]*IProposalExecutor")
        self.assertIsNotNone(shutil.which("cast"))
        for expected_signature, expected_selector in EXPECTED_CALLBACK_SELECTORS.items():
            with self.subTest(signature=expected_signature):
                name = expected_signature.split("(", 1)[0]
                self.assertEqual(function_signature(core_source, name), expected_signature)
                result = subprocess.run(
                    ["cast", "sig", expected_signature],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.stdout.strip(), expected_selector)

    def test_deploy_validation_checks_all_executor_and_manager_bindings(self):
        source = DEPLOY_SOURCE.read_text()
        action_start = source.index("function _validateAction")
        group_chat_start = source.index("function _validateGroupChat")
        action_validation = source[action_start:group_chat_start]
        for getter in (
            "MINT_ADDRESS",
            "SUBMIT_ADDRESS",
            "VOTE_ADDRESS",
            "STAKE_ADDRESS",
            "MEMBER_NFT_ADDRESS",
            "PHASE_ADDRESS",
        ):
            self.assertEqual(action_validation.count(f"actionExecutor.{getter}()"), 1)
        self.assertIn("groupService.GROUP_ACTION_EXECUTOR_ADDRESS()", action_validation)
        self.assertIn("groupService.LAUNCH_ADDRESS()", action_validation)

        for manager in (
            "tokenMainManager",
            "tokenGovManager",
            "groupActionMainManager",
            "groupActionGovManager",
        ):
            self.assertIn(f"_validateManager(deployed.{manager}", source)
        for manager, label in (
            ("groupActionMainManager", "GroupActionMainManager"),
            ("groupActionGovManager", "GroupActionGovManager"),
        ):
            self.assertIn(
                f'_validateActionManager(deployed.{manager}, "{label}"',
                source,
            )
        for getter in (
            "GROUP_CHAT_ADDRESS",
            "GROUP_ADDRESS",
            "BAN_SOURCE_ADDRESS",
            "BEFORE_POST_PLUGIN_ADDRESS",
            "AFTER_POST_PLUGIN_ADDRESS",
            "STAKE_ADDRESS",
            "LAUNCH_ADDRESS",
            "PHASE_ADDRESS",
            "VOTE_ADDRESS",
        ):
            self.assertIn(f"IManagerBase(manager).{getter}()", source)
        for getter in (
            "RECENT_ROUNDS",
            "SUBMIT_ADDRESS",
        ):
            self.assertIn(f"IGroupActionChatManager(manager).{getter}()", source)

    def test_verify_script_uses_the_new_executor_and_manager_bindings(self):
        source = VERIFY_SOURCE.read_text()
        for executor in ("LP_EXECUTOR", "GROUP_ACTION_EXECUTOR", "GROUP_SERVICE_EXECUTOR"):
            for getter in (
                "MINT_ADDRESS()",
                "SUBMIT_ADDRESS()",
                "VOTE_ADDRESS()",
                "STAKE_ADDRESS()",
                "MEMBER_NFT_ADDRESS()",
                "PHASE_ADDRESS()",
            ):
                self.assertRegex(
                    source,
                    rf"call \"\${executor}\" '{re.escape(getter)}",
                )
        for name, variable in (
            ("TokenMainManager", "TOKEN_MAIN_MANAGER"),
            ("TokenGovManager", "TOKEN_GOV_MANAGER"),
            ("GroupActionMainManager", "GROUP_ACTION_MAIN_MANAGER"),
            ("GroupActionGovManager", "GROUP_ACTION_GOV_MANAGER"),
        ):
            self.assertRegex(source, rf'check_manager "{name}" "\${variable}"')
        self.assertIn(
            'for action_manager in "$GROUP_ACTION_MAIN_MANAGER" "$GROUP_ACTION_GOV_MANAGER"; do',
            source,
        )
        for getter in (
            "RECENT_ROUNDS()",
            "SUBMIT_ADDRESS()",
        ):
            self.assertIn(f'call "$action_manager" \'{getter}', source)
        self.assertIn('call "$manager" \'VOTE_ADDRESS()(address)\'', source)

    def test_verify_report_records_live_runtime_keccak_and_build_mode(self):
        source = VERIFY_SOURCE.read_text()
        helper = RUNTIME_CODE_SOURCE.read_text()
        readme = (ROOT / "README.md").read_text()
        self.assertIn('source "$ROOT/script/lib/runtime-code.sh"', source)
        self.assertIn(
            'python3 "$ROOT/script/export.py" --code-bindings "$JSON"',
            source,
        )
        self.assertIn(
            "deployment address table cannot be parsed as the 39-entry schema",
            source,
        )
        self.assertIn('runtime_code_evidence "$address"', source)
        self.assertIn("EXPECTED_CODE_ROWS=39", source)
        self.assertIn("指纹覆盖合约数", source)
        self.assertIn("运行时代码 Keccak-256", source)
        self.assertIn("| 复现模式 | $SOURCE_MODE |", source)
        self.assertIn("SOURCE_MODE=\"PINNED=1（按 siblings.lock 选择固定依赖快照）\"", source)
        self.assertIn("say \"  全部检查通过 — 报告已写入", source)
        self.assertIn("say \"  验证失败 — 请查看", source)
        self.assertIn("尚未铸造的索引为 ${UNCLAIMED_INDEX}", source)
        self.assertNotIn("$UNCLAIMED_INDEX）", source)
        self.assertIn("provenance.repos", source)
        # Appending through a second descriptor lets the footer overwrite the first checks.
        self.assertIn('} >"$REPORT"', source)
        self.assertNotIn('>>"$REPORT"', source)
        self.assertIn('if [ "${#CODE_ROWS[@]}" -gt 0 ]', source)
        self.assertIn("make bootstrap$PINNED_ARG$PORT_ARG", source)
        self.assertIn("make verify$PINNED_ARG$PORT_ARG", source)
        self.assertIn("cast code $PHASE --rpc-url $RPC_URL | cast keccak", source)
        self.assertNotIn("cast code <address>", source)
        self.assertIn("EXPORT_DIR=\"$PWD/export\" make verify PORT=9010", readme)
        self.assertIn(
            'code="$(cast code "$1" --rpc-url "$RPC_URL" 2>/dev/null)"',
            helper,
        )
        self.assertIn('digest="$(cast keccak "$code" 2>/dev/null)"', helper)
        self.assertIn("^0x([0-9a-f]{2})+$", helper)
        self.assertIn("^0x[0-9a-f]{64}$", helper)

    def test_runtime_code_evidence_is_offline_and_rejects_invalid_evidence(self):
        helper = str(RUNTIME_CODE_SOURCE)
        valid = subprocess.run(
            [
                "bash",
                "-c",
                """
set -u
source "$1"
real_cast="$(command -v cast)"
cast() {
    if [ "$1" = "code" ]; then
        printf '%s\\n' "0x60006000"
        return
    fi
    "$real_cast" "$@"
}
RPC_URL="http://offline.invalid"
runtime_code_evidence "0x0000000000000000000000000000000000000001"
""",
                "bash",
                helper,
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertEqual(
            valid.stdout.splitlines(),
            [
                "4\t0x5e3ce470a8506d55e59815db7232a08774174ae0c7fdb2fbc81a49e4e242b0d6",
            ],
        )

        for malformed_code in ("", "0x", "0x0", "0xzz"):
            with self.subTest(malformed_code=malformed_code):
                result = subprocess.run(
                    [
                        "bash",
                        "-c",
                        """
set -u
source "$1"
cast() {
    if [ "$1" = "code" ]; then
        printf '%s\\n' "$MALFORMED_CODE"
        return
    fi
    printf '%s\\n' "$VALID_DIGEST"
}
RPC_URL="http://offline.invalid"
if runtime_code_evidence "0x0000000000000000000000000000000000000001"; then
    exit 0
fi
exit 7
""",
                        "bash",
                        helper,
                    ],
                    env={
                        **os.environ,
                        "MALFORMED_CODE": malformed_code,
                        "VALID_DIGEST": "0x" + "0" * 64,
                    },
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 7, result.stdout + result.stderr)

        invalid_digest = subprocess.run(
            [
                "bash",
                "-c",
                """
set -u
source "$1"
cast() {
    if [ "$1" = "code" ]; then
        printf '%s\\n' "0x6000"
        return
    fi
    printf '%s\\n' "0xnot-a-keccak-digest"
}
RPC_URL="http://offline.invalid"
if runtime_code_evidence "0x0000000000000000000000000000000000000001"; then
    exit 0
fi
exit 9
""",
                "bash",
                helper,
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            invalid_digest.returncode,
            9,
            invalid_digest.stdout + invalid_digest.stderr,
        )

    def test_action_manager_abi_surface_is_defined_in_sources(self):
        interface = GROUP_ACTION_CHAT_MANAGER_INTERFACE.read_text()
        manager_base_interface = MANAGER_BASE_INTERFACE.read_text()
        for source_path, type_code in (
            (GROUP_ACTION_MAIN_MANAGER_SOURCE, "am"),
            (GROUP_ACTION_GOV_MANAGER_SOURCE, "ag"),
        ):
            with self.subTest(manager=source_path.stem):
                source = source_path.read_text()
                self.assertEqual(
                    constructor_parameter_types(source),
                    ["address", "address", "address", "address", "uint256"],
                )
                self.assertIn(f'return "{type_code}";', source)
        self.assertRegex(interface, r"function\s+executorByGroupId\s*\(\s*")
        self.assertRegex(interface, r"function\s+RECENT_ROUNDS\s*\(\s*\)")
        self.assertRegex(interface, r"function\s+SUBMIT_ADDRESS\s*\(\s*\)")
        self.assertRegex(manager_base_interface, r"function\s+VOTE_ADDRESS\s*\(\s*\)")
        self.assertIn(
            "error ActionNotExist(\n        address tokenAddress,\n        uint256 actionId\n    );",
            interface,
        )

    def test_final_executor_artifacts_define_the_exported_library_set(self):
        group_join = executor_link_targets("GroupJoin")
        self.assertEqual(set(group_join), {"GroupJoinStorage"})
        group_action = executor_link_targets("GroupActionExecutor")
        group_service = executor_link_targets("GroupServiceExecutor")
        linked_libraries = set(group_join) | set(group_action) | set(group_service)
        self.assertEqual(linked_libraries, EXPECTED_LINKED_LIBRARIES)
        for source_by_contract in (group_join, group_action, group_service):
            for sources in source_by_contract.values():
                self.assertEqual(len(sources), 1)
        library_address_keys = {
            re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).upper() + "_LIBRARY_ADDRESS"
            for name in linked_libraries
        }
        exported_address_keys = set(EXPECTED_ADDRESS_KEYS) | library_address_keys
        self.assertEqual(
            len(exported_address_keys),
            len(EXPECTED_ADDRESS_KEYS) + len(linked_libraries),
        )

    def test_stop_only_kills_the_repo_anvil_for_the_selected_endpoint(self):
        source = (ROOT / "script" / "local.sh").read_text()
        start_identity = re.search(
            r"process_start_identity\(\)\s*\{(.*?)^\}",
            source,
            re.DOTALL | re.MULTILINE,
        )
        endpoint_identity = re.search(
            r"process_matches_anvil_endpoint\(\)\s*\{(.*?)^\}",
            source,
            re.DOTALL | re.MULTILINE,
        )
        ownership = re.search(
            r"pid_matches_recorded_anvil\(\)\s*\{(.*?)^\}",
            source,
            re.DOTALL | re.MULTILINE,
        )
        self.assertIsNotNone(start_identity)
        self.assertIsNotNone(endpoint_identity)
        self.assertIsNotNone(ownership)
        self.assertIn('-o lstart=', start_identity.group(1))
        self.assertIn("shasum -a 256", start_identity.group(1))
        self.assertIn('-o comm=', endpoint_identity.group(1))
        self.assertIn('-o command=', endpoint_identity.group(1))
        for argument, expected in (
            ("--chain-id", '"$CHAIN_ID"'),
            ("--host", '"$ANVIL_HOST"'),
            ("--port", '"$ANVIL_PORT"'),
        ):
            self.assertIn(argument, endpoint_identity.group(1))
            self.assertIn(expected, endpoint_identity.group(1))
        self.assertIn('current_identity" = "$recorded_identity', ownership.group(1))
        self.assertIn("process_matches_anvil_endpoint", ownership.group(1))

        stop = re.search(r"cmd_stop\(\)\s*\{(.*?)^\}", source, re.DOTALL | re.MULTILINE)
        self.assertIsNotNone(stop)
        self.assertIn('pid_matches_recorded_anvil "$pid" "$rec_host" "$rec_port" "$recorded_identity"', stop.group(1))
        self.assertIn("leaving it and the pid file alone", stop.group(1))

    @staticmethod
    def _process_identity(started: str) -> str:
        normalized = " ".join(started.split()) + "\n"
        return hashlib.sha256(normalized.encode()).hexdigest()

    @staticmethod
    def _wait_for_process_exit(pid: int, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.01)
        raise AssertionError(f"known fixture process {pid} did not exit")

    @classmethod
    def _stop_ignoring_child(cls, pid: int) -> None:
        try:
            os.kill(pid, signal.SIGUSR1)
        except ProcessLookupError:
            pass
        cls._wait_for_process_exit(pid)

    def _prepare_local_fixture(
        self,
        root: Path,
        *,
        startup_tools: bool = False,
        startup_ignores_term: bool = False,
    ) -> Path:
        (root / "script").mkdir()
        shutil.copy2(ROOT / "remappings.txt", root / "remappings.txt")
        shutil.copy2(ROOT / "script" / "local.sh", root / "script" / "local.sh")
        shutil.copytree(ROOT / "script" / "lib", root / "script" / "lib")
        shutil.copytree(ROOT / "params" / "anvil31337_dev", root / "params" / "test")
        shutil.copytree(ROOT / "fixtures", root / "fixtures")

        bin_dir = root / "bin"
        bin_dir.mkdir()
        cast = bin_dir / "cast"
        cast.write_text(
            "#!/bin/sh\n"
            'if [ "$1 $2" = "wallet private-key" ]; then echo 0x01; exit 0; fi\n'
            'if [ "$1 $2" = "wallet address" ]; then echo 0x0000000000000000000000000000000000000001; exit 0; fi\n'
            'if [ "$1" = "compute-address" ]; then echo 0xcA11bde05977b3631167028862bE2a173976CA11; exit 0; fi\n'
            'if [ "$1" = "chain-id" ] && [ -f "$MOCK_ANVIL_READY" ] && [ "${MOCK_RPC_READY:-0}" = "1" ]; then '
            'echo "${MOCK_RPC_CHAIN_ID:-31337}"; exit 0; fi\n'
            "exit 99\n"
        )
        ps = bin_dir / "ps"
        ps.write_text(
            "#!/usr/bin/env python3\n"
            "import os\n"
            "import sys\n"
            "import time\n"
            "if len(sys.argv) == 5 and sys.argv[1] == '-p' and sys.argv[3] == '-o':\n"
            "    capture = os.environ.get('MOCK_PS_CAPTURE')\n"
            "    if capture:\n"
            "        with open(capture, 'w') as output:\n"
            "            output.write(sys.argv[2])\n"
            "    field = sys.argv[4]\n"
            "    if field == 'stat=':\n"
            "        try:\n"
            "            os.kill(int(sys.argv[2]), 0)\n"
            "        except (ProcessLookupError, ValueError):\n"
            "            raise SystemExit(0)\n"
            "        marker = os.environ.get('MOCK_TERM_MARKER')\n"
            "        if os.environ.get('MOCK_PS_TERM_EXIT') == '1' and marker and os.path.exists(marker):\n"
            "            print('Z')\n"
            "        else:\n"
            "            print(os.environ.get('MOCK_PS_STATE', 'S'))\n"
            "        raise SystemExit(0)\n"
            "    key = {'comm=': 'MOCK_PS_COMM', 'command=': 'MOCK_PS_COMMAND', 'lstart=': 'MOCK_PS_START'}.get(field)\n"
            "    if key is not None:\n"
            "        if field == 'lstart=' and os.environ.get('MOCK_PS_FAIL_START') == '1':\n"
            "            ready = os.environ['MOCK_ANVIL_READY']\n"
            "            deadline = time.monotonic() + 2\n"
            "            while not os.path.exists(ready) and time.monotonic() < deadline:\n"
            "                time.sleep(0.01)\n"
            "            raise SystemExit(1)\n"
            "        print(os.environ[key])\n"
            "        raise SystemExit(0)\n"
            "raise SystemExit(2)\n"
        )
        cast.chmod(0o755)
        ps.chmod(0o755)

        if startup_tools:
            anvil = bin_dir / "anvil"
            if startup_ignores_term:
                anvil.write_text(
                    "#!/usr/bin/env python3\n"
                    "import os\n"
                    "import signal\n"
                    "import time\n"
                    "def on_term(signum, frame):\n"
                    "    with open(os.environ['MOCK_TERM_MARKER'], 'a') as output:\n"
                    "        output.write('1')\n"
                    "def stop(signum, frame):\n"
                    "    raise SystemExit(0)\n"
                    "signal.signal(signal.SIGTERM, on_term)\n"
                    "signal.signal(signal.SIGUSR1, stop)\n"
                    "print('mock anvil log', flush=True)\n"
                    "with open(os.environ['MOCK_ANVIL_READY'], 'w') as output:\n"
                    "    output.write(str(os.getpid()))\n"
                    "while True:\n"
                    "    time.sleep(1)\n"
                )
            else:
                anvil.write_text(
                    "#!/bin/sh\n"
                    'printf \'%s\' "$$" >"$MOCK_ANVIL_READY"\n'
                    "exec /bin/sleep 30\n"
                )
            fast_sleep = bin_dir / "sleep"
            fast_sleep.write_text("#!/bin/sh\nexit 0\n")
            anvil.chmod(0o755)
            fast_sleep.chmod(0o755)
        return bin_dir

    def _run_local(
        self,
        root: Path,
        bin_dir: Path,
        command: str,
        *,
        observed_comm: str,
        observed_command: str,
        observed_start: str,
        rpc_ready: bool = False,
        rpc_chain_id: str = "31337",
        fail_start_identity: bool = False,
        capture_ps_pid: Optional[Path] = None,
        ps_state: str = "S",
        ps_term_exit: bool = False,
        term_marker: Optional[Path] = None,
        timeout: int = 10,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(root / "script" / "local.sh"), command],
            env={
                **os.environ,
                "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
                "PROFILE": "test",
                "ANVIL_PORT": "9555",
                "MOCK_PS_COMM": observed_comm,
                "MOCK_PS_COMMAND": observed_command,
                "MOCK_PS_START": observed_start,
                "MOCK_PS_FAIL_START": "1" if fail_start_identity else "0",
                "MOCK_PS_CAPTURE": str(capture_ps_pid) if capture_ps_pid is not None else "",
                "MOCK_PS_STATE": ps_state,
                "MOCK_PS_TERM_EXIT": "1" if ps_term_exit else "0",
                "MOCK_TERM_MARKER": str(term_marker) if term_marker is not None else "",
                "MOCK_ANVIL_READY": str(root / ".anvil" / "9555" / "mock-anvil-started"),
                "MOCK_RPC_READY": "1" if rpc_ready else "0",
                "MOCK_RPC_CHAIN_ID": rpc_chain_id,
                "BOOTSTRAP_ACTIVE": "1",
            },
            text=True,
            capture_output=True,
            timeout=timeout,
        )

    def _run_owner_case(
        self,
        command: str,
        *,
        recorded_port: str = "9555",
        recorded_start: str = "Wed Dec  2 02:00:00 2026",
        observed_comm: str = "anvil",
        observed_command: Optional[str] = None,
        observed_start: Optional[str] = None,
        legacy_record: bool = False,
        startup_tools: bool = False,
        rpc_ready: bool = False,
        rpc_chain_id: str = "31337",
        fail_start_identity: bool = False,
        ignore_sigterm: bool = False,
        expected_term_signals: Optional[str] = None,
        expect_success: bool = False,
        expected_text: Optional[str] = None,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="anvil-owner-test-") as directory:
            root = Path(directory)
            bin_dir = self._prepare_local_fixture(root, startup_tools=startup_tools)
            if observed_command is None:
                observed_command = (
                    f"anvil --chain-id 31337 --host 127.0.0.1 --port {recorded_port}"
                )
            if observed_start is None:
                observed_start = recorded_start

            runtime = root / ".anvil" / "9555"
            runtime.mkdir(parents=True)
            sentinel = runtime / "keep.runtime"
            sentinel.write_text("preserve")
            log = runtime / "anvil.log"
            log.write_text("preserve log\n")
            term_marker = runtime / "term-signals"
            fixture_env = {**os.environ, "MOCK_TERM_MARKER": str(term_marker)}
            if ignore_sigterm:
                fixture = subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        "import os, signal, time\n"
                        "signals = 0\n"
                        "def ignore_term(signum, frame):\n"
                        "    global signals\n"
                        "    signals += 1\n"
                        "    with open(os.environ['MOCK_TERM_MARKER'], 'w') as output:\n"
                        "        output.write(str(signals))\n"
                        "signal.signal(signal.SIGTERM, ignore_term)\n"
                        "while True:\n"
                        "    time.sleep(1)\n",
                    ],
                    env=fixture_env,
                )
            else:
                fixture = subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        "import os, signal, time\n"
                        "def stop(signum, frame):\n"
                        "    with open(os.environ['MOCK_TERM_MARKER'], 'w') as output:\n"
                        "        output.write('1')\n"
                        "    raise SystemExit(0)\n"
                        "signal.signal(signal.SIGTERM, stop)\n"
                        "while True:\n"
                        "    time.sleep(1)\n",
                    ],
                    env=fixture_env,
                )
            try:
                pid_file = runtime / "anvil.pid"
                if legacy_record:
                    record = f"{fixture.pid} 127.0.0.1 {recorded_port}\n"
                else:
                    identity = self._process_identity(recorded_start)
                    record = f"{fixture.pid} 127.0.0.1 {recorded_port} {identity}\n"
                pid_file.write_text(record)

                result = self._run_local(
                    root,
                    bin_dir,
                    command,
                    observed_comm=observed_comm,
                    observed_command=observed_command,
                    observed_start=observed_start,
                    rpc_ready=rpc_ready,
                    rpc_chain_id=rpc_chain_id,
                    fail_start_identity=fail_start_identity,
                    ps_term_exit=not ignore_sigterm,
                    term_marker=term_marker,
                )
                output = result.stdout + result.stderr
                if expect_success:
                    self.assertEqual(result.returncode, 0, output)
                    self.assertFalse(pid_file.exists(), output)
                    self.assertTrue(sentinel.exists(), output)
                    fixture.wait(timeout=5)
                    self.assertIsNotNone(fixture.poll(), "verified owned fixture was not stopped")
                else:
                    self.assertNotEqual(result.returncode, 0, output)
                    if expected_text is not None:
                        self.assertIn(expected_text, output)
                    self.assertTrue(pid_file.exists(), output)
                    self.assertEqual(pid_file.read_text(), record, output)
                    self.assertTrue(sentinel.exists(), output)
                    self.assertEqual(log.read_text(), "preserve log\n", output)
                    self.assertIsNone(fixture.poll(), "unverified fixture process was changed")
                    if expected_term_signals is not None:
                        self.assertEqual(term_marker.read_text(), expected_term_signals, output)
                    if startup_tools:
                        self.assertFalse(
                            (root / ".anvil" / "9555" / "mock-anvil-started").exists(),
                            output,
                        )
            finally:
                if fixture.poll() is None:
                    fixture.terminate()
                    try:
                        fixture.wait(timeout=0.5)
                    except subprocess.TimeoutExpired:
                        fixture.kill()
                        fixture.wait(timeout=5)

    def test_stop_accepts_exact_recorded_process_identity(self):
        self._run_owner_case("stop", expect_success=True)

    def test_stop_preserves_record_when_process_ignores_sigterm(self):
        self._run_owner_case(
            "stop",
            ignore_sigterm=True,
            expected_text="did not exit within 5 seconds",
            expected_term_signals="1",
        )

    def test_stop_rejects_port_prefix_even_with_matching_identity(self):
        self._run_owner_case(
            "stop",
            observed_command="anvil --chain-id 31337 --host 127.0.0.1 --port 95550",
            expected_text="process identity or exact endpoint does not match",
        )

    def test_stop_rejects_anvil_name_only_in_arguments(self):
        self._run_owner_case(
            "stop",
            observed_comm="sleep",
            observed_command="/bin/sleep anvil --chain-id 31337 --host 127.0.0.1 --port 9555",
            expected_text="process identity or exact endpoint does not match",
        )

    def test_stop_rejects_recycled_pid_start_identity(self):
        self._run_owner_case(
            "stop",
            observed_start="Thu Dec  3 03:00:00 2026",
            expected_text="process identity or exact endpoint does not match",
        )

    def test_stop_rejects_live_legacy_three_field_record(self):
        self._run_owner_case(
            "stop",
            legacy_record=True,
            expected_text="legacy three-field record has no startup identity",
        )

    def test_clean_preserves_runtime_when_pid_identity_changed(self):
        self._run_owner_case(
            "clean",
            observed_start="Thu Dec  3 03:00:00 2026",
            expected_text="clean aborted before removing runtime",
        )

    def test_clean_preserves_runtime_when_live_endpoint_record_differs(self):
        self._run_owner_case(
            "clean",
            recorded_port="95550",
            expected_text="records 127.0.0.1:95550, not 127.0.0.1:9555",
        )

    def test_anvil_protects_live_valid_record_before_bootstrap_without_rpc(self):
        self._run_owner_case(
            "anvil",
            startup_tools=True,
            expected_text="bootstrap refuses to reuse the live pid",
        )

    def test_anvil_protects_live_valid_record_before_unexpected_rpc_bootstrap(self):
        self._run_owner_case(
            "anvil",
            startup_tools=True,
            rpc_ready=True,
            rpc_chain_id="1",
            expected_text="bootstrap refuses to reuse the live pid",
        )

    def test_anvil_protects_unprovable_live_record_before_launch(self):
        self._run_owner_case(
            "anvil",
            startup_tools=True,
            legacy_record=True,
            fail_start_identity=True,
            expected_text="legacy three-field record with no startup identity",
        )

    def test_anvil_removes_only_a_complete_dead_record_before_launch(self):
        with tempfile.TemporaryDirectory(prefix="anvil-stale-record-test-") as directory:
            root = Path(directory)
            bin_dir = self._prepare_local_fixture(root, startup_tools=True)
            runtime = root / ".anvil" / "9555"
            runtime.mkdir(parents=True)
            log = runtime / "anvil.log"
            log.write_text("old log\n")
            dead = subprocess.Popen([sys.executable, "-c", "pass"])
            dead.wait(timeout=5)
            identity = self._process_identity("Wed Dec  2 02:00:00 2026")
            (runtime / "anvil.pid").write_text(
                f"{dead.pid} 127.0.0.1 9555 {identity}\n"
            )

            result = self._run_local(
                root,
                bin_dir,
                "anvil",
                observed_comm="anvil",
                observed_command="anvil --chain-id 31337 --host 127.0.0.1 --port 9555",
                observed_start="Wed Dec  2 02:00:00 2026",
            )
            output = result.stdout + result.stderr
            self.assertIn(f"removed stale pid record for exited pid {dead.pid}", output)
            self.assertNotIn("old log", log.read_text(), output)
            self.assertNotEqual(result.returncode, 0, output)
            self.assertFalse((runtime / "anvil.pid").exists(), output)

    def test_anvil_writes_identity_after_compatible_three_field_prefix(self):
        with tempfile.TemporaryDirectory(prefix="anvil-start-test-") as directory:
            root = Path(directory)
            bin_dir = self._prepare_local_fixture(root, startup_tools=True)
            started = "Wed Dec  2 02:00:00 2026"
            fields: list[str] = []
            try:
                result = self._run_local(
                    root,
                    bin_dir,
                    "anvil",
                    observed_comm="anvil",
                    observed_command="anvil --chain-id 31337 --host 127.0.0.1 --port 9555",
                    observed_start=started,
                    rpc_ready=True,
                )
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                pid_file = root / ".anvil" / "9555" / "anvil.pid"
                fields = pid_file.read_text().split()
                self.assertEqual(len(fields), 4, fields)
                self.assertRegex(fields[0], r"^[1-9][0-9]*$")
                self.assertEqual(fields[1:3], ["127.0.0.1", "9555"])
                self.assertEqual(fields[3], self._process_identity(started))

                stopped = self._run_local(
                    root,
                    bin_dir,
                    "stop",
                    observed_comm="anvil",
                    observed_command="anvil --chain-id 31337 --host 127.0.0.1 --port 9555",
                    observed_start=started,
                )
                stop_output = stopped.stdout + stopped.stderr
                self.assertEqual(stopped.returncode, 0, stop_output)
                self.assertFalse(pid_file.exists(), stop_output)
            finally:
                if fields:
                    try:
                        os.kill(int(fields[0]), signal.SIGTERM)
                    except ProcessLookupError:
                        pass

    def test_anvil_startup_failure_removes_unverifiable_pid_record(self):
        with tempfile.TemporaryDirectory(prefix="anvil-startup-test-") as directory:
            root = Path(directory)
            bin_dir = self._prepare_local_fixture(root, startup_tools=True)
            started = "Wed Dec  2 02:00:00 2026"
            result = self._run_local(
                root,
                bin_dir,
                "anvil",
                observed_comm="anvil",
                observed_command="anvil --chain-id 31337 --host 127.0.0.1 --port 9555",
                observed_start=started,
            )
            output = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, output)
            self.assertIn("stopped the verified startup pid", output)
            self.assertFalse((root / ".anvil" / "9555" / "anvil.pid").exists(), output)

    def test_anvil_readiness_timeout_preserves_live_pid_record_and_log(self):
        with tempfile.TemporaryDirectory(prefix="anvil-readiness-term-test-") as directory:
            root = Path(directory)
            bin_dir = self._prepare_local_fixture(
                root,
                startup_tools=True,
                startup_ignores_term=True,
            )
            runtime = root / ".anvil" / "9555"
            runtime.mkdir(parents=True)
            captured_pid = runtime / "ps-pid"
            term_marker = runtime / "term-signals"
            pid: Optional[int] = None
            try:
                result = self._run_local(
                    root,
                    bin_dir,
                    "anvil",
                    observed_comm="anvil",
                    observed_command="anvil --chain-id 31337 --host 127.0.0.1 --port 9555",
                    observed_start="Wed Dec  2 02:00:00 2026",
                    capture_ps_pid=captured_pid,
                    term_marker=term_marker,
                    # The SIGTERM-ignoring startup polls for its full 5 seconds; allow
                    # headroom for that loop on a busy machine.
                    timeout=30,
                )
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("remained live after SIGTERM", output)
                pid_file = runtime / "anvil.pid"
                fields = pid_file.read_text().split()
                self.assertEqual(len(fields), 4, fields)
                pid = int(fields[0])
                self.assertEqual(int(captured_pid.read_text()), pid)
                self.assertEqual(fields[1:3], ["127.0.0.1", "9555"])
                self.assertEqual(fields[3], self._process_identity("Wed Dec  2 02:00:00 2026"))
                self.assertEqual(term_marker.read_text(), "1")
                self.assertIn("mock anvil log", (runtime / "anvil.log").read_text())
            finally:
                if pid is None and captured_pid.exists():
                    pid = int(captured_pid.read_text())
                if pid is not None:
                    self._stop_ignoring_child(pid)

    def test_anvil_identity_failure_timeout_preserves_unverified_pid_evidence(self):
        with tempfile.TemporaryDirectory(prefix="anvil-identity-term-test-") as directory:
            root = Path(directory)
            bin_dir = self._prepare_local_fixture(
                root,
                startup_tools=True,
                startup_ignores_term=True,
            )
            runtime = root / ".anvil" / "9555"
            runtime.mkdir(parents=True)
            captured_pid = runtime / "ps-pid"
            term_marker = runtime / "term-signals"
            pid: Optional[int] = None
            try:
                result = self._run_local(
                    root,
                    bin_dir,
                    "anvil",
                    observed_comm="anvil",
                    observed_command="anvil --chain-id 31337 --host 127.0.0.1 --port 9555",
                    observed_start="Wed Dec  2 02:00:00 2026",
                    fail_start_identity=True,
                    capture_ps_pid=captured_pid,
                    term_marker=term_marker,
                    # The SIGTERM-ignoring startup polls for its full 5 seconds; allow
                    # headroom for that loop on a busy machine.
                    timeout=30,
                )
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("process identity could not be recorded", output)
                self.assertIn("remained live after SIGTERM", output)
                pid_file = runtime / "anvil.pid"
                fields = pid_file.read_text().split()
                self.assertEqual(len(fields), 3, fields)
                pid = int(fields[0])
                self.assertEqual(int(captured_pid.read_text()), pid)
                self.assertEqual(fields[1:], ["127.0.0.1", "9555"])
                self.assertEqual(term_marker.read_text(), "1")
                self.assertIn("mock anvil log", (runtime / "anvil.log").read_text())
            finally:
                if pid is None and captured_pid.exists():
                    pid = int(captured_pid.read_text())
                if pid is not None:
                    self._stop_ignoring_child(pid)

    def test_anvil_does_not_accept_ready_endpoint_without_owned_process(self):
        with tempfile.TemporaryDirectory(prefix="anvil-ready-owner-test-") as directory:
            root = Path(directory)
            bin_dir = self._prepare_local_fixture(root, startup_tools=True)
            pid: Optional[int] = None
            try:
                result = self._run_local(
                    root,
                    bin_dir,
                    "anvil",
                    observed_comm="sleep",
                    observed_command=(
                        "/bin/sleep anvil --chain-id 31337 --host 127.0.0.1 --port 9555"
                    ),
                    observed_start="Wed Dec  2 02:00:00 2026",
                    rpc_ready=True,
                )
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("pid launched by this repo no longer matches", output)
                pid_file = root / ".anvil" / "9555" / "anvil.pid"
                self.assertTrue(pid_file.exists(), output)
                pid = int(pid_file.read_text().split()[0])
            finally:
                if pid is not None:
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    self._wait_for_process_exit(pid)

    def test_anvil_failed_identity_capture_terminates_launched_child(self):
        with tempfile.TemporaryDirectory(prefix="anvil-identity-failure-test-") as directory:
            root = Path(directory)
            bin_dir = self._prepare_local_fixture(root, startup_tools=True)
            captured_pid = root / ".anvil" / "9555" / "ps-pid"
            result = self._run_local(
                root,
                bin_dir,
                "anvil",
                observed_comm="anvil",
                observed_command="anvil --chain-id 31337 --host 127.0.0.1 --port 9555",
                observed_start="Wed Dec  2 02:00:00 2026",
                fail_start_identity=True,
                capture_ps_pid=captured_pid,
            )
            output = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, output)
            self.assertIn("process identity could not be recorded", output)
            self.assertFalse((root / ".anvil" / "9555" / "anvil.pid").exists(), output)
            self.assertTrue(captured_pid.exists(), output)
            pid = int(captured_pid.read_text())
            self._wait_for_process_exit(pid)


if __name__ == "__main__":
    unittest.main()
