#!/usr/bin/env python3
"""Build and reconcile a group-service round using the local Anvil signers."""
from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import contextmanager

from export import ZERO_ADDRESS, run_cast
from phase import PhaseChain


UNIT = 10**18
# Leave completed historical rounds available for the client's lookback queries.
FIRST_SCENARIO_ROUND = 9
OWNER, MEMBER, PROVIDER, PARTNER, GOVERNOR, VERIFIER = range(1, 7)
ROLES = {
    "partner": PARTNER, "member": MEMBER, "owner": OWNER,
    "provider": PROVIDER, "governor": GOVERNOR, "verifier": VERIFIER,
}
PROPOSERS = (OWNER, PROVIDER, PARTNER, GOVERNOR)
ACTION, OTHER_ACTION, SERVICE, OTHER_SERVICE = range(1, 5)
GROUP = "GroupActionExecutor"
SERVICES = "GroupServiceExecutor"
HISTORY = {PARTNER: 30, PROVIDER: 15}
CURRENT = {PARTNER: 25, PROVIDER: 10}
MESSAGES = [
    (OWNER, "本轮一起整理社群指南，欢迎补充新成员常问的问题。"),
    (MEMBER, "我已整理行动参与流程，补充了体验额度的使用方法。"),
    (PROVIDER, "我来校对额度说明，并核对本轮的资助记录。"),
]


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def array(*items):
    return "[" + ",".join(map(str, items)) + "]"


def tokens(amount):
    whole, fraction = divmod(amount, UNIT)
    return f"{whole}.{fraction:018d}"


class Scenarios:
    def __init__(self, chain):
        self.chain = chain
        self.addresses = {k: v["address"] for k, v in chain.deployment["contracts"].items()}
        self.token = self.addresses["LOVE20Token"]
        self.output = chain.export_dir / "scenarios.json"
        self.block = "latest"
        snapshot = json.loads((chain.export_dir / "airdrop/anvil31337_dev.json").read_text())
        self.accounts = {i: entry["account"] for i, entry in enumerate(snapshot["entries"], 1)}
        unlocked = {address.lower() for address in chain.rpc("eth_accounts")}
        for member in ROLES.values():
            check(self.accounts[member].lower() in unlocked, f"Account #{member} missing from this Anvil")

    def read(self, contract, signature, *args):
        values = json.loads(run_cast(
            "call", self.addresses[contract], signature, *map(str, args),
            "--block", self.block, "--json", "--rpc-url", self.chain.rpc_url,
        ))
        return values[0] if len(values) == 1 else values

    def send(self, member, contract, signature, *args, value=0):
        result = run_cast(
            "send", self.addresses[contract], signature, *map(str, args), "--value", str(value),
            "--unlocked", "--from", self.accounts[member], "--rpc-url", self.chain.rpc_url,
            "--timeout", "20", "--json",
        )
        receipt = json.loads(result)
        check(int(receipt["status"], 16) == 1, f"{contract}.{signature} failed: {receipt['transactionHash']}")

    def approve(self, member, spender, amount, token="LOVE20Token"):
        self.send(member, token, "approve(address,uint256)", self.addresses[spender], amount)

    def prepare_roles(self):
        # Fund one additional identity without consuming the five unclaimed airdrop entries.
        name = "Testdev-verifier"
        cost = int(self.read("MemberNFT", "calculateMintCost(string)(uint256)", name))
        self.send(GOVERNOR, "LOVE20Token", "transfer(address,uint256)", self.accounts[VERIFIER], cost + 10000 * UNIT)
        self.approve(VERIFIER, "MemberNFT", cost)
        self.send(VERIFIER, "MemberNFT", "mint(string)", name)
        self.approve(VERIFIER, GROUP, 100 * UNIT)

        # The owner already has governance power from SeedFlow. Each proposal needs its own submitter.
        deadline = self.chain.head()[1] + 1200
        for member in (PROVIDER, PARTNER, GOVERNOR):
            self.send(member, "WETH9", "deposit()", value=10 * UNIT)
            self.approve(member, "Stake", 10 * UNIT, "WETH9")
            self.approve(member, "Stake", 20000 * UNIT)
            self.send(member, "Stake", "stakeLiquidity(address,uint256,uint256,uint256,uint256,uint256)",
                      self.token, 20000 * UNIT, 10 * UNIT, 2, member, deadline)

    def propose(self, business_round):
        action_data = run_cast(
            "abi-encode", "f((address,uint256,uint256,uint256,uint256,uint256,uint256,string[],string[]))",
            f"({self.token},{100 * UNIT},{UNIT},{UNIT},{50 * UNIT},{9 * UNIT // 10},1,[贡献记录],[本轮完成的工作])",
        ).strip()

        def service_data(multiplier, verifier_percent, provider_percent):
            return run_cast(
                "abi-encode", "f((address,uint256,uint256,uint256[]))",
                f"({self.token},{multiplier},{verifier_percent * UNIT // 100},[{provider_percent * UNIT // 100}])",
            ).strip()

        proposals = [
            ("社群内容共创", "撰写和校对社群指南，提交本轮贡献记录。", GROUP, action_data),
            ("新成员答疑", "整理新成员的常见问题和解答。", GROUP, action_data),
            ("链群运营服务", "支持链群日常运营和公共验证。", SERVICES, service_data(0, 25, 20)),
            ("成员体验服务", "支持体验代币提供者和成员辅导。", SERVICES, service_data(UNIT // 2, 15, 10)),
        ]
        for member, (title, details, executor, data) in zip(PROPOSERS, proposals):
            body = f"({title},{details},{self.addresses[executor]},1,{data})"
            self.send(member, "Submit", "submitNewProposal(address,uint256,(string,string,address,uint8,bytes),bytes,uint256)",
                      self.token, member, body, "0x", business_round)
        for action in (ACTION, OTHER_ACTION):
            self.send(VERIFIER, GROUP, "joinVerifierCandidate(address,uint256,uint256,string)",
                      self.token, action, VERIFIER, "核对贡献记录并公开评分")

    def vote(self, business_round):
        ballot = run_cast("abi-encode", "f(uint256)", str(VERIFIER)).strip()
        self.send(GOVERNOR, "Vote", "vote(address,uint256,uint256[],uint256[],bytes[],uint256)",
                  self.token, GOVERNOR, array(ACTION, OTHER_ACTION, SERVICE, OTHER_SERVICE),
                  array(40 * UNIT, 20 * UNIT, 25 * UNIT, 15 * UNIT), array(ballot, ballot, "0x", "0x"), business_round)

    def next_round(self, business_round):
        self.chain.next()
        self.chain.auto()
        for proposal, member in enumerate(PROPOSERS, 1):
            self.send(member, "Submit", "submit(address,uint256,uint256,bytes,uint256)",
                      self.token, member, proposal, "0x", business_round)
        self.vote(business_round)

    def participate(self):
        self.approve(OWNER, "GroupManager", 200 * UNIT)
        for action in (ACTION, OTHER_ACTION):
            self.send(OWNER, "GroupManager", "activateGroup(address,uint256,uint256,string)",
                      self.token, action, OWNER, "社群共建小组")

        def join(member, action, amount, record, provider=0):
            self.send(member, "GroupJoin", "join(address,uint256,uint256,uint256,uint256,uint256,string[])",
                      self.token, action, OWNER, member, amount * UNIT, provider, array(record))

        self.approve(OWNER, "GroupJoin", 300 * UNIT)
        self.approve(PROVIDER, "GroupJoin", 400 * UNIT)
        self.approve(MEMBER, "GroupJoin", 80 * UNIT)
        join(OWNER, ACTION, 300, "整理社群指南目录")
        join(PROVIDER, ACTION, 200, "校对指南并提供体验额度")
        self.send(PROVIDER, "GroupJoin", "addProviderQuotas(address,uint256,uint256,uint256[],uint256[])",
                  self.token, OWNER, PROVIDER, array(MEMBER), array(200 * UNIT))
        join(MEMBER, ACTION, 100, "撰写行动参与流程", PROVIDER)
        join(MEMBER, OTHER_ACTION, 80, "整理新成员提问和解答")

    def configure(self, shares):
        ratios = [percent * UNIT // 100 for percent in shares.values()]
        self.send(OWNER, SERVICES, "setPartners(address,uint256,uint256,uint256[],uint256[])",
                  self.token, ACTION, OWNER, array(*shares), array(*ratios))

    def verify_actions(self, business_round):
        for action, scores in [(ACTION, array(100, 90, 95)), (OTHER_ACTION, array(100))]:
            self.send(VERIFIER, GROUP, "submitOriginScores(address,uint256,uint256,uint256,uint256,uint256[],uint256)",
                      self.token, action, VERIFIER, OWNER, 0, scores, business_round)

    def check_shares(self, business_round, expected):
        signature = "partners(address,uint256,uint256,uint256)(uint256[],uint256[])"
        members, ratios = self.read(SERVICES, signature, self.token, business_round, ACTION, OWNER)
        check(list(map(int, members)) == list(expected) and
              list(map(int, ratios)) == [p * UNIT // 100 for p in expected.values()],
              f"Partner ratios differ from the fixture for round {business_round}")
        check(self.read(SERVICES, signature, self.token, business_round, OTHER_ACTION, OWNER) == [[], []],
              f"Unexpected partner configuration on the second action for round {business_round}")

    def service_budget(self, business_round, service):
        # This fixture has one group and every proposal meets the vote threshold.
        key = (self.token, business_round)
        pool = int(self.read("Mint", "proposalReward(address,uint256)(uint256)", *key))
        votes = int(self.read("Vote", "voteAmountByProposalId(address,uint256,uint256)(uint256)", *key, service))
        total_votes = int(self.read("Vote", "totalVoteAmount(address,uint256)(uint256)", *key))
        check(0 < votes <= total_votes, f"Missing votes for service #{service}")
        reward = pool * votes // total_votes
        amount, status = self.read("Mint", "proposalRewardSettlement(address,uint256,uint256)(uint256,uint8)",
                                   *key, service)
        check(int(status) in (0, 1) and reward == int(amount) > 0, f"Service #{service} reward mismatch")
        verifier = int(self.read(SERVICES, "publicVerifierRatio(address,uint256)(uint256)", self.token, service))
        multiplier = int(self.read(SERVICES, "govRatioMultiplier(address,uint256)(uint256)", self.token, service))
        uncapped = reward * (UNIT - verifier) // UNIT
        budget = uncapped
        if multiplier:
            phase = business_round + 2
            power = int(self.read("Stake", "govPower(address,uint256,uint256)(uint256)", self.token, phase, OWNER))
            total = int(self.read("Stake", "totalGovPower(address,uint256)(uint256)", self.token, phase))
            check(0 < power <= total, "Missing historical governance power")
            cap = (power * UNIT // total) * multiplier // UNIT
            budget = min(uncapped, reward * cap // UNIT)
        observed = self.read(SERVICES, "groupOwnerRewardBudget(address,uint256,uint256,uint256)(uint256,uint256)",
                             *key, service, OWNER)
        check(list(map(int, observed)) == [budget, uncapped], f"Service #{service} owner budget mismatch")
        print(f"Service #{service}: reward={tokens(reward)}, before cap={tokens(uncapped)}, budget={tokens(budget)}")
        return budget

    def reconcile(self, business_round, *, fresh=False):
        # Freeze every read, including claim status, at one block even if the node is mining.
        self.block = str(self.chain.head()[0])
        print(f"Round {business_round}, block {self.block}, token {self.token}")
        self.check_shares(business_round, HISTORY)
        if fresh:
            self.check_shares(business_round + 1, CURRENT)
        key = (self.token, business_round)
        source = int(self.read(GROUP, "generatedActionRewardByGroupId(address,uint256,uint256,uint256)(uint256)",
                               *key, ACTION, OWNER))
        total = int(self.read(GROUP, "totalGeneratedActionRewardByGroupId(address,uint256,uint256)(uint256)", *key, OWNER))
        fallback = int(self.read(
            GROUP, "providerGeneratedActionRewardByGroupIdByLayer(address,uint256,uint256,uint256,uint256,uint256)(uint256)",
            *key, ACTION, OWNER, OWNER, 0,
        ))
        check(0 < fallback < source < total, "Expected two paid actions and a nonzero external provider share")
        check(int(self.read(GROUP, "totalGeneratedActionReward(address,uint256)(uint256)", *key)) == total,
              "Expected exactly one group receiving this round's action rewards")
        print(f"Action #{ACTION}: source={tokens(source)}, group={tokens(total)}, owner layer={tokens(fallback)}")
        for service in (SERVICE, OTHER_SERVICE):
            budget = self.service_budget(business_round, service)
            ratio, = self.read(SERVICES, "providerIncentiveRatios(address,uint256)(uint256[])", self.token, service)
            provider_budget = budget * int(ratio) // UNIT
            # Preserve the contract's two independent floors before adding the group owner's fallback.
            pool = (budget - provider_budget) * source // total + provider_budget * fallback // total
            print(f"  Provider layer={tokens(provider_budget)}, partnership pool={tokens(pool)}")
            for partner, percent in HISTORY.items():
                amount, paid = self.read(
                    SERVICES,
                    "partnerRewardBySourceActionIdByGroupId(address,uint256,uint256,uint256,uint256,uint256)(uint256,bool)",
                    *key, service, ACTION, OWNER, partner,
                )
                check(int(amount) == pool * percent // 100 > 0, f"Service #{service} partner #{partner} amount mismatch")
                if fresh:
                    check(paid == (partner == PROVIDER and service == SERVICE), "Unexpected partner mint status")
                pending, minted, _ = self.read(SERVICES, "partnerReward(address,uint256,uint256,uint256)(uint256,uint256,uint8)",
                                               *key, service, partner)
                expected = (0, int(amount)) if paid else (int(amount), 0)
                check((int(pending), int(minted)) == expected, "Partner summary does not match the source reward")
                print(f"  Partner #{partner} ({percent}%): {tokens(int(amount))}, paid={paid}")

    def metadata(self, business_round):
        roles = []
        for role, member in ROLES.items():
            address = self.read("MemberNFT", "ownerOf(uint256)(address)", member)
            check(address.lower() == self.accounts[member].lower(), f"Unexpected owner of member #{member}")
            name = self.read("MemberNFT", "memberName(uint256)(string)", member)
            roles.append({"id": role, "address": address, "memberId": str(member), "name": name})
        return {
            "chainId": self.chain.deployment["chainId"], "deployBlock": self.chain.deployment["deployBlock"],
            "round": str(business_round), "roles": roles,
        }

    @contextmanager
    def rollback_on_error(self):
        mode, interval = self.chain.mode()
        snapshot = self.chain.rpc("evm_snapshot")
        try:
            yield
        except BaseException:
            check(self.chain.rpc("evm_revert", snapshot), "Could not revert the incomplete scenario")
            if mode == "interval":
                self.chain.speed(interval)
            elif mode == "manual":
                self.chain.pause()
            else:
                self.chain.auto()
            raise

    def check_chat(self):
        messages, _ = self.read(
            "GroupChat", "messages(uint256,uint256,uint256,bool)"
            "((uint256,uint256,address,uint256,uint256,string,uint256,uint256,uint256[],bool,uint256)[],uint256)",
            OWNER, 0, len(MESSAGES), "false",
        )
        check([(int(message[1]), message[5]) for message in messages] == MESSAGES,
              "Group #1 is already in use by a different chat")

    def chat(self):
        existing = json.loads(self.output.read_text())
        check(existing == self.metadata(int(existing["round"])), "Run make scenarios first")
        info = self.read("GroupChat", "chatInfo(uint256)((uint256,address,bool,bool,address,address,address,address,address,uint256,uint256))", OWNER)
        if info[2]:
            self.check_chat()
        else:
            state = self.chain.status()
            check(state["mode"] == "auto", "Run make phase-auto on this port before seeding the chat")
            check(state["remainingBlocks"] > 1 + len(MESSAGES), "Too few blocks left in the current phase")
            with self.rollback_on_error():
                self.send(OWNER, "GroupChat", "activateChat(uint256,address,address,address,address)",
                          OWNER, ZERO_ADDRESS, ZERO_ADDRESS, ZERO_ADDRESS, ZERO_ADDRESS)
                for sender, content in MESSAGES:
                    self.send(sender, "GroupChat", "post(uint256,uint256,string,uint256[],bool,uint256)",
                              OWNER, sender, content, "[]", "false", 0)
                self.check_chat()
        print(f"Verified chat #{OWNER}, {len(MESSAGES)} opening messages, block {self.chain.head()[0]}")

    def run(self, check_only):
        _, count = self.read("Submit", "proposalIds(address,uint256,uint256,bool)(uint256[],uint256)",
                             self.token, 0, 1, "false")
        if check_only or (int(count) and self.output.exists()):
            existing = json.loads(self.output.read_text())
            created = int(self.read("Submit", "proposalCreatedRound(address,uint256)(uint256)", self.token, ACTION))
            self.reconcile(created)
            check(existing == self.metadata(created), "Scenario file does not match this deployment")
            print(f"Verified round {created}: {self.output}")
            return
        check(int(count) == 0 and int(self.read("MemberNFT", "totalSupply()(uint256)")) == 5,
              "The scenario requires a fresh local bootstrap with five members and no proposals")
        self.output.unlink(missing_ok=True)  # Clean up a previous instance on the same port.
        with self.rollback_on_error():
            self.chain.pause()
            height, _ = self.chain.head()
            start, _ = self.chain.phase_info(FIRST_SCENARIO_ROUND - 1, height)
            if height < start:
                self.chain.mine(start - height)
            self.chain.next()
            self.chain.auto()
            business_round = self.chain.call("currentPhase()(uint256)")
            self.prepare_roles()
            self.propose(business_round)
            self.vote(business_round)
            self.next_round(business_round + 1)
            self.participate()
            self.next_round(business_round + 2)
            self.configure(HISTORY)
            self.verify_actions(business_round)
            self.next_round(business_round + 3)
            self.configure(CURRENT)
            self.send(
                PROVIDER, SERVICES, "mintPartnerRewardBySourceActionIdByGroupId(address,uint256,uint256,uint256,uint256,uint256)",
                self.token, business_round, SERVICE, ACTION, OWNER, PROVIDER,
            )
            self.reconcile(business_round, fresh=True)
            data = self.metadata(business_round)
            temporary = self.output.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            temporary.replace(self.output)
        print(f"Created group-service round {business_round}: {self.output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="only verify a previously seeded scenario")
    mode.add_argument("--chat", action="store_true", help="activate a self-managed chat and post three messages")
    args = parser.parse_args()
    chain = PhaseChain(os.environ.get("ANVIL_PORT", ""))
    with chain.lock():
        scenarios = Scenarios(chain)
        if args.chat:
            scenarios.chat()
        else:
            scenarios.run(args.check)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"scenarios: {error}")
