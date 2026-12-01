#!/usr/bin/env python3
"""Regression checks for the Anvil deployment and export composition.

The real end-to-end check remains `make bootstrap` plus `make verify` on a fresh isolated chain.
These tests pin the source-level contract: create ordering, Core and GroupAction bindings, exported
address keys, and the new GroupActionChatManager ABI. They never start a chain or write exported
artifacts.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOY_SOURCE = ROOT / "script" / "DeployLocal.s.sol"
VERIFY_SOURCE = ROOT / "script" / "verify.sh"
EXPORT_SOURCE = ROOT / "script" / "export.py"
SIBLINGS_PREFIX = ".siblings-pinned" if os.environ.get("PINNED") == "1" else ".siblings"
BUILD_OUT = ROOT / os.environ.get("FOUNDRY_OUT", "out")
CORE_CALLBACK_INTERFACE = (
    ROOT / SIBLINGS_PREFIX / "core" / "src" / "interfaces" / "IProposalExecutor.sol"
)
ACTION_EXECUTOR_INTERFACE = (
    ROOT / SIBLINGS_PREFIX / "action" / "src" / "interfaces" / "IActionExecutor.sol"
)
GROUP_ACTION_CHAT_MANAGER_SOURCE = (
    ROOT / SIBLINGS_PREFIX / "group-chat" / "src" / "managers" / "GroupActionChatManager.sol"
)
GROUP_ACTION_CHAT_MANAGER_INTERFACE = (
    ROOT / SIBLINGS_PREFIX / "group-chat" / "src" / "interfaces" / "managers" / "IGroupActionChatManager.sol"
)

EXPECTED_CALLBACK_SELECTORS = {
    "onProposalCreated(address,uint256,bytes)": "0x6426a9bf",
    "onProposalSubmitted(address,uint256,uint256,uint256,bytes)": "0x2f86e899",
    "onProposalVoted(address,uint256,uint256,uint256,uint256,bytes)": "0xed08ecde",
}

EXPECTED_LINKED_LIBRARIES = {
    "GroupActionJoin",
    "GroupActionManager",
    "GroupActionRewards",
    "GroupActionVerify",
    "GroupServiceMemberRewards",
    "GroupServiceRecipients",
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
    "GROUP_ACTION_CHAT_MANAGER_ADDRESS",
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
    "GroupActionExecutor": ("GROUP_ACTION_EXECUTOR_ADDRESS", "action"),
    "GroupServiceExecutor": ("GROUP_SERVICE_EXECUTOR_ADDRESS", "action"),
    "GroupAdmin": ("GROUP_ADMIN_ADDRESS", "group-chat"),
    "GroupChat": ("GROUP_CHAT_ADDRESS", "group-chat"),
    "GroupChatBanList": ("GROUP_CHAT_BAN_LIST_ADDRESS", "group-chat"),
    "AdminBanSource": ("ADMIN_BAN_SOURCE_ADDRESS", "group-chat"),
    "GovVotedBanSource": ("GOV_VOTED_BAN_SOURCE_ADDRESS", "group-chat"),
    "GroupMember": ("GROUP_MEMBER_ADDRESS", "group-chat"),
    "GroupMemberScope": ("GROUP_MEMBER_SCOPE_ADDRESS", "group-chat"),
    "GroupJoinScopeSource": ("GROUP_JOIN_SCOPE_SOURCE_ADDRESS", "group-chat"),
    "TokenMainManager": ("TOKEN_MAIN_MANAGER_ADDRESS", "group-chat"),
    "TokenGovManager": ("TOKEN_GOV_MANAGER_ADDRESS", "group-chat"),
    "GroupActionChatManager": ("GROUP_ACTION_CHAT_MANAGER_ADDRESS", "group-chat"),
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
    match = re.search(r"constructor\s*\((.*?)\)\s*TokenManagerBase\s*\(", source, re.DOTALL)
    if match is None:
        raise AssertionError("missing GroupActionChatManager constructor")
    return [parameter.split()[0] for parameter in match.group(1).split(",")]


def executor_link_targets(executor: str) -> dict[str, set[str]]:
    artifact = BUILD_OUT / f"{executor}.sol" / f"{executor}.json"
    if not artifact.is_file():
        raise AssertionError(f"missing {artifact}; run `forge build --force --deny warnings` first")
    references = json.loads(artifact.read_text())["bytecode"]["linkReferences"]
    targets: dict[str, set[str]] = {}
    action_prefix = f"{SIBLINGS_PREFIX}/action/"
    for source, contracts in references.items():
        if not source.startswith(action_prefix):
            raise AssertionError(f"{executor} links outside Action: {source}")
        for contract in contracts:
            targets.setdefault(contract, set()).add(source)
    return targets


class DeployScriptsTest(unittest.TestCase):
    def test_deploy_local_writes_the_exact_30_address_keys(self):
        source = DEPLOY_SOURCE.read_text()
        actual = set(re.findall(r'vm\.serializeAddress\(out,\s*"([A-Z0-9_]+)"', source))
        self.assertEqual(actual, EXPECTED_ADDRESS_KEYS)
        self.assertEqual(len(actual), 30)

    def test_export_contract_mapping_is_exact(self):
        module = load_export_module()
        self.assertEqual(module.CONTRACTS, EXPECTED_CONTRACTS)
        self.assertEqual(len(module.CONTRACTS), 30)
        self.assertEqual(
            {key for key, _ in module.CONTRACTS.values()},
            EXPECTED_ADDRESS_KEYS,
        )

    def test_export_abi_sources_use_the_new_manager(self):
        module = load_export_module()
        self.assertIn("GroupActionChatManager", module.ABI_SOURCES)
        self.assertNotIn("Action" + "Target", module.ABI_SOURCES)
        self.assertEqual(len(module.ABI_SOURCES), 21)

    def test_executor_creation_order_and_constructor_inputs(self):
        source = DEPLOY_SOURCE.read_text()
        required = (
            "new LpExecutor(deployed.mint)",
            "new GroupActionExecutor(deployed.mint)",
            "new GroupServiceExecutor(deployed.groupActionExecutor)",
        )
        positions = []
        for expression in required:
            self.assertIn(expression, source)
            positions.append(source.index(expression))
        self.assertEqual(positions, sorted(positions))
        self.assertLess(max(positions), source.index("new GroupAdmin"))

        manager = re.search(
            r"new GroupActionChatManager\((.*?)\)\s*\)\s*;",
            source,
            re.DOTALL,
        )
        self.assertIsNotNone(manager)
        arguments = re.findall(
            r"deployed\.(?:groupChat|govVotedBanSource|vote|groupActionExecutor)"
            r"|params\.(?:beforePostPlugin|afterPostPlugin|actionRecentRounds)",
            manager.group(1),
        )
        self.assertEqual(
            arguments,
            [
                "deployed.groupChat",
                "deployed.govVotedBanSource",
                "params.beforePostPlugin",
                "params.afterPostPlugin",
                "deployed.vote",
                "deployed.groupActionExecutor",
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
                    "deployed.vote",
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

        self.assertIn("_validateManager(deployed.groupActionChatManager", source)
        for getter in (
            "GROUP_CHAT_ADDRESS",
            "GROUP_ADDRESS",
            "BAN_SOURCE_ADDRESS",
            "BEFORE_POST_PLUGIN_ADDRESS",
            "AFTER_POST_PLUGIN_ADDRESS",
            "STAKE_ADDRESS",
            "LAUNCH_ADDRESS",
            "PHASE_ADDRESS",
        ):
            self.assertIn(f"IManagerBase(manager).{getter}()", source)
        self.assertIn("GROUP_ACTION_EXECUTOR_ADDRESS()", source)
        self.assertIn("RECENT_ROUNDS()", source)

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
            ("GroupActionChatManager", "GROUP_ACTION_CHAT_MANAGER"),
        ):
            self.assertRegex(source, rf'check_manager "{name}" "\${variable}"')
        self.assertIn(
            'call "$GROUP_ACTION_CHAT_MANAGER" \'GROUP_ACTION_EXECUTOR_ADDRESS()',
            source,
        )
        self.assertIn('call "$GROUP_ACTION_CHAT_MANAGER" \'RECENT_ROUNDS()', source)

    def test_new_manager_abi_surface_is_defined_in_sources(self):
        source = GROUP_ACTION_CHAT_MANAGER_SOURCE.read_text()
        interface = GROUP_ACTION_CHAT_MANAGER_INTERFACE.read_text()
        self.assertEqual(
            constructor_parameter_types(source),
            ["address", "address", "address", "address", "address", "address", "uint256"],
        )
        self.assertRegex(interface, r"function\s+GROUP_ACTION_EXECUTOR_ADDRESS\s*\(\s*\)")
        self.assertRegex(interface, r"function\s+RECENT_ROUNDS\s*\(\s*\)")

    def test_final_executor_artifacts_define_the_exported_library_set(self):
        group_action = executor_link_targets("GroupActionExecutor")
        group_service = executor_link_targets("GroupServiceExecutor")
        linked_libraries = set(group_action) | set(group_service)
        self.assertEqual(linked_libraries, EXPECTED_LINKED_LIBRARIES)
        for source_by_contract in (group_action, group_service):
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
        helper = re.search(
            r"pid_matches_anvil_endpoint\(\)\s*\{(.*?)^\}",
            source,
            re.DOTALL | re.MULTILINE,
        )
        self.assertIsNotNone(helper)
        for argument in ("--chain-id ${CHAIN_ID}", "--host ${ANVIL_HOST}", "--port ${ANVIL_PORT}"):
            self.assertIn(argument, helper.group(1))

        stop = re.search(r"cmd_stop\(\)\s*\{(.*?)^\}", source, re.DOTALL | re.MULTILINE)
        self.assertIsNotNone(stop)
        self.assertIn('if pid_matches_anvil_endpoint "$pid"; then', stop.group(1))
        self.assertIn("leaving it alone", stop.group(1))


if __name__ == "__main__":
    unittest.main()
