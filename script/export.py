#!/usr/bin/env python3
"""Build the frontend-facing export from a finished deployment.

Inputs:
    $DEPLOYMENT_INPUTS_FILE                      saved source, ABI, deployment and seed record
    $EXPORT_DIR/deployments/<profile>.addresses.json  flat {UPPER_SNAKE -> 0x...} from DeployLocal
    $EXPORT_DIR/libraries.json                    deployed Action libraries
    $FOUNDRY_BROADCAST/DeployLocal.s.sol/31337/runLocal-latest.json  deployer + block numbers
    $FOUNDRY_BROADCAST/DeployLibraries.s.sol/31337/runLibraries-latest.json
    $AIRDROP_SNAPSHOT_FILE                        merkle root / total share / provenance
    the running node (`RPC_URL`, or the saved profile endpoint) for factory.feeTo()

Outputs:
    $EXPORT_DIR/deployments/<profile>.json   one file with chainId, deploy block, every contract address
                                        + the block it was deployed in + the airdropDistributor/univ2
                                        metadata
    $EXPORT_DIR/abis/<Contract>.json         the `abi` array only, for the contracts the frontend calls
    $EXPORT_DIR/airdrop/<profile>.json       copy of the snapshot so the frontend never reads fixtures/

The public profile parameters are captured at deployment. A successful seed records the counts it
used. The deployer comes from the deployment receipts, and feeTo() is read from the factory.
Missing inputs fail the export.

ABI provenance: `make deploy` records the ABI arrays from its own Foundry output and the published
DEX artifacts. `make export` pairs those arrays and the Git source record with the same broadcasts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"

# ------------------------------------------------------------------------------------------------
# contract name -> the org-convention address key it is exported under
# ------------------------------------------------------------------------------------------------
CONTRACTS = {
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
    # periphery / tools (appended to DeployLocal's sequence, see that file's Order note)
    "BatchTransfer": ("BATCH_TRANSFER_ADDRESS", "tools"),
    "LOVE20Hub": ("HUB_ADDRESS", "periphery"),
}

LINKED_LIBRARIES = (
    "GroupJoinStorage",
    "GroupActionRewards",
    "GroupActionVerify",
    "GroupServiceMemberRewards",
    "GroupServicePartners",
)

EVM_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")

# ------------------------------------------------------------------------------------------------
# ABI sources: the deployment's Foundry output and the published DEX artifacts it reads.
# ------------------------------------------------------------------------------------------------
BUILD_OUT = ROOT / os.environ.get("FOUNDRY_OUT", "out")
BROADCAST_DIR = ROOT / os.environ.get("FOUNDRY_BROADCAST", "broadcast")
EXPORT_DIR = ROOT / os.environ.get("EXPORT_DIR", "export")
SIBLINGS_PREFIX = os.environ.get("SIBLINGS_PREFIX", ".siblings")
DEX_BUILD = ROOT / os.environ.get("DEX_ARTIFACT_ROOT", f"{SIBLINGS_PREFIX}/dex/build")
DEX_ABI_SOURCES = {
    "UniswapV2Factory": "core/UniswapV2Factory.sol/UniswapV2Factory.json",
    "UniswapV2Router02": "periphery/UniswapV2Router02.sol/UniswapV2Router02.json",
    "UniswapV2Pair": "core/UniswapV2Pair.sol/UniswapV2Pair.json",
}

ABI_SOURCES = {
    **{
        name: BUILD_OUT / f"{name}.sol" / f"{name}.json"
        for name in (
            "AirdropDistributor", "LOVE20Token", "Phase", "Launch", "MemberNFT", "Stake",
            "Submit", "Vote", "Mint", "LpExecutor", "GroupManager", "GroupMemberRelation",
            "GroupJoin", "GroupActionExecutor", "GroupServiceExecutor",
            "GroupChat", "GroupActionMainManager", "GroupActionGovManager", "BatchTransfer", "LOVE20Hub",
            "GroupAdmin", "GroupMember", "GroupChatBanList", "AdminBanSource", "GovVotedBanSource",
            "GroupMemberScopeSource", "GroupJoinScopeSource", "TokenMainManager", "TokenGovManager",
        )
    },
    **{name: DEX_BUILD / path for name, path in DEX_ABI_SOURCES.items()},
    "WETH9": BUILD_OUT / "WETH9Configurable.sol" / "WETH9Configurable.json",
    "Multicall3": BUILD_OUT / "IMulticall3.sol" / "IMulticall3.json",
}

SOURCE_REPOS = ("core", "action", "group-chat", "libs", "dex", "periphery", "tools")


def fail(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(1)


def read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None


def library_address_key(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).upper() + "_LIBRARY_ADDRESS"


def validate_code_bindings(deployment) -> list[tuple[str, str]]:
    """Validate and return the exact contract/library name-to-address table."""
    if not isinstance(deployment, dict):
        raise ValueError("deployment root must be a JSON object")
    contracts = deployment.get("contracts")
    addresses = deployment.get("addresses")
    libraries = deployment.get("libraries")
    for field, value in (
        ("contracts", contracts),
        ("addresses", addresses),
        ("libraries", libraries),
    ):
        if not isinstance(value, dict):
            raise ValueError(f"{field} must be a JSON object")

    expected = [
        (name, key, group)
        for name, (key, group) in CONTRACTS.items()
    ]
    expected.extend(
        (name, library_address_key(name), "action-library")
        for name in LINKED_LIBRARIES
    )
    if (
        len(CONTRACTS) != 34
        or len(LINKED_LIBRARIES) != 5
        or len(expected) != 39
        or len({name for name, _, _ in expected}) != 39
    ):
        raise ValueError(
            "code binding spec must contain CONTRACTS=34 plus LINKED_LIBRARIES=5, "
            f"found contracts={len(CONTRACTS)}, libraries={len(LINKED_LIBRARIES)}, "
            f"unique names={len({name for name, _, _ in expected})}"
        )
    expected_names = {name for name, _, _ in expected}
    expected_keys = {key for _, key, _ in expected}
    if set(contracts) != expected_names:
        raise ValueError(
            "contracts name set mismatch: "
            f"missing={sorted(expected_names - set(contracts))}, "
            f"unexpected={sorted(set(contracts) - expected_names)}"
        )
    if set(addresses) != expected_keys:
        raise ValueError(
            "addresses key set mismatch: "
            f"missing={sorted(expected_keys - set(addresses))}, "
            f"unexpected={sorted(set(addresses) - expected_keys)}"
        )
    expected_libraries = set(LINKED_LIBRARIES)
    if set(libraries) != expected_libraries:
        raise ValueError(
            "libraries name set mismatch: "
            f"missing={sorted(expected_libraries - set(libraries))}, "
            f"unexpected={sorted(set(libraries) - expected_libraries)}"
        )

    bindings = []
    seen: dict[str, str] = {}
    for name, key, group in expected:
        entry = contracts[name]
        if not isinstance(entry, dict):
            raise ValueError(f"contracts.{name} must be a JSON object")
        if entry.get("group") != group:
            raise ValueError(
                f"contracts.{name}.group is {entry.get('group')!r}, expected {group!r}"
            )
        contract_address = entry.get("address")
        table_address = addresses[key]
        if not isinstance(contract_address, str) or not EVM_ADDRESS_RE.fullmatch(contract_address):
            raise ValueError(
                f"contracts.{name}.address is not a 0x-prefixed 20-byte hex address: "
                f"{contract_address!r}"
            )
        if not isinstance(table_address, str) or not EVM_ADDRESS_RE.fullmatch(table_address):
            raise ValueError(
                f"addresses.{key} is not a 0x-prefixed 20-byte hex address: {table_address!r}"
            )
        if contract_address.lower() != table_address.lower():
            raise ValueError(
                f"{name} address mismatch: contracts={contract_address}, addresses.{key}={table_address}"
            )
        if group == "action-library":
            library_address = libraries[name]
            if not isinstance(library_address, str) or not EVM_ADDRESS_RE.fullmatch(library_address):
                raise ValueError(
                    f"libraries.{name} is not a 0x-prefixed 20-byte hex address: {library_address!r}"
                )
            if contract_address.lower() != library_address.lower():
                raise ValueError(
                    f"{name} address mismatch: contracts={contract_address}, libraries={library_address}"
                )
        normalized = contract_address.lower()
        if normalized in seen:
            raise ValueError(
                f"duplicate exported address {contract_address}: {seen[normalized]} and {name}"
            )
        seen[normalized] = name
        bindings.append((name, contract_address))
    return bindings


def run_cast(*args: str) -> str:
    """Run `cast` and return stdout; fail with the tool's own stderr if it doesn't exit 0."""
    try:
        result = subprocess.run(["cast", *args], capture_output=True, text=True)
    except FileNotFoundError:
        fail("cast not found on PATH - Foundry is required for the on-chain metadata")
    if result.returncode != 0:
        fail(f"cast {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def checksum_address(address: str) -> str:
    """EIP-55 checksum via `cast` (the address book is consumed by a JS frontend)."""
    value = run_cast("to-check-sum-address", address).strip()
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        fail(f"cast to-check-sum-address returned an unexpected value: {value!r}")
    return value


def cast_call_address(rpc_url: str, to: str, signature: str) -> str:
    """Call a view function returning one address and return it checksummed."""
    value = run_cast("call", to, signature, "--rpc-url", rpc_url).strip().splitlines()
    value = value[0].strip() if value else ""
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        fail(f"{to}.{signature} returned an unexpected value: {value!r}")
    return checksum_address(value)


def cast_call(rpc_url: str, to: str, signature: str, *args: str) -> str:
    """Run `cast call` and return the first line of stdout (one return value)."""
    value = run_cast("call", to, signature, *args, "--rpc-url", rpc_url).strip()
    return value.splitlines()[0].strip() if value else ""


def cast_call_tuple(rpc_url: str, to: str, signature: str, *args: str) -> list:
    """Run `cast call --json` for one struct/tuple return and return its fields.

    Without `--json` cast prints the already-decoded human tuple `(0x…, 0x…, 2, …)`, which is
    lossy for strings (snapshotUri may contain commas). `--json` wraps the single return value in
    an array, `[[field0, field1, …]]`, whose elements are plain JSON strings.
    """
    out = run_cast("call", to, signature, *args, "--json", "--rpc-url", rpc_url).strip()
    try:
        value = json.loads(out)
    except json.JSONDecodeError:
        fail(f"{to}.{signature} did not return JSON: {out!r}")
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], list):
        value = value[0]
    if not isinstance(value, list):
        fail(f"{to}.{signature} returned an unexpected shape: {value!r}")
    return value


def expand_params_value(value: str) -> str:
    """Mirror params_expand_value() in script/lib/params.sh (lexical 1e18 / 1_000 expansion).

    Kept identical on purpose: the deploy scripts consume the shell loader's expansion and this
    script consumes the same files, so `1e17,4e17,7e17` must become the same decimal strings in
    both. Anything that does not match the two numeric forms is returned unchanged.
    """
    items = []
    for raw in value.split(","):
        item = raw.strip()
        match = re.fullmatch(r"([0-9][0-9_]*)[eE]([0-9]+)", item)
        if match:
            item = match.group(1).replace("_", "") + "0" * int(match.group(2))
        elif re.fullmatch(r"[0-9][0-9_]*", item):
            item = item.replace("_", "")
        items.append(item)
    return ",".join(items)


def parse_params_file(path: Path) -> dict[str, str]:
    """Parse one .params file with the lexical rules documented in script/lib/params.sh."""
    values: dict[str, str] = {}
    for raw_line in path.read_text().splitlines():
        line = raw_line.lstrip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            fail(f"invalid key in {path}: {key}")
        if value.startswith(('"', "'")):
            # A whole-quoted value keeps its content verbatim (so it may contain '#').
            value = value[1:-1]
        else:
            # Remove an unquoted ` # comment` suffix, matching the shell loader.
            value = re.sub(r"[ \t]+#.*$", "", value).rstrip()
        values[key] = expand_params_value(value)
    return values


def require_param(params, key: str) -> str:
    value = params.get(key, "")
    if value == "":
        fail(f"params/{os.environ.get('PROFILE', 'anvil31337_dev')}/*.params does not define {key}")
    return value


def param_uint(params, key: str) -> int:
    raw = require_param(params, key)
    try:
        value = int(raw)
    except ValueError:
        fail(f"{key} is not a decimal integer: {raw!r}")
    if value < 0:
        fail(f"{key} is negative: {raw!r}")
    return value


def canonical_rpc_url(params: dict[str, str]) -> str:
    """The profile's own endpoint. Deliberately not the PORT override: it is what a fresh
    `make bootstrap` serves, so the committed export stays reproducible off this machine."""
    return f"http://{require_param(params, 'ANVIL_HOST')}:{require_param(params, 'ANVIL_PORT')}"


def seed_counts() -> dict[str, int]:
    return {
        "seedAccountCount": param_uint(os.environ, "SEED_ACCOUNT_COUNT"),
        "seedMemberCount": param_uint(os.environ, "SEED_MEMBER_COUNT"),
    }


def profile_metadata(profile: str) -> dict:
    directory = ROOT / "params" / profile
    # local.sh already loaded the values used by Forge. Only capture public fields.
    params = os.environ
    core_params = {key: params[key] for key in parse_params_file(directory / "core.params")}
    return {
        "rpcUrl": canonical_rpc_url(parse_params_file(directory / "network.params")),
        "coreParams": core_params,
        "params": {
            "tokenName": require_param(params, "TOKEN_NAME"),
            "tokenSymbol": require_param(params, "TOKEN_SYMBOL"),
            "phaseOriginBlocks": param_uint(params, "PHASE_ORIGIN_BLOCKS"),
            "phaseOriginPhaseBlocks": param_uint(params, "PHASE_ORIGIN_PHASE_BLOCKS"),
            "phaseTargetSeconds": param_uint(params, "PHASE_TARGET_SECONDS"),
            **seed_counts(),
        },
        "airdrop": {
            "claimableFromRound": param_uint(params, "GENESIS_AIRDROP_CLAIMABLE_FROM_ROUND"),
            "intendedSnapshotUri": require_param(params, "GENESIS_AIRDROP_SNAPSHOT_URI"),
        },
    }


def snapshot_bytes() -> bytes:
    path = ROOT / require_param(os.environ, "AIRDROP_SNAPSHOT_FILE")
    if not path.is_file():
        fail(f"missing airdrop snapshot {path} - run `make fixture` first")
    return path.read_bytes()


def deployer_from_broadcast(path: Path) -> str:
    """The actual sender of the deployment transactions, from forge's broadcast receipts.

    `DEPLOYER_ADDRESS` is derived from the mnemonic by local.sh; the broadcast is the chain-visible
    record and therefore the authority for what the frontend should call the deployer. When both
    are present they must agree, so a mnemonic/index change cannot silently mislabel an export.
    """
    data = read_json(path)
    if not data:
        fail(f"missing deploy broadcast {path} - run `make deploy` first")
    senders = {str(r.get("from", "")).lower() for r in data.get("receipts", []) if r.get("from")}
    senders.discard("")
    if len(senders) != 1:
        fail(f"{path} has {len(senders)} transaction senders, expected exactly one deployer")
    sender = senders.pop()
    expected = os.environ.get("DEPLOYER_ADDRESS", "")
    if expected and expected.lower() != sender:
        fail(f"broadcast sender {sender} disagrees with DEPLOYER_ADDRESS {expected}")
    return checksum_address(sender)


def broadcast_blocks(path: Path) -> dict[str, int]:
    """address(lowercase) -> block number, from one forge broadcast file."""
    data = read_json(path)
    if not data:
        print(f"warning: broadcast file not found: {path} (block numbers will be 0)", file=sys.stderr)
        return {}
    receipts = {r["transactionHash"].lower(): r for r in data.get("receipts", [])}
    blocks: dict[str, int] = {}

    for tx in data.get("transactions", []):
        address = tx.get("contractAddress")
        if not address:
            continue
        receipt = receipts.get((tx.get("hash") or "").lower())
        if receipt:
            blocks[address.lower()] = int(receipt["blockNumber"], 16) if isinstance(
                receipt["blockNumber"], str
            ) else int(receipt["blockNumber"])
    return blocks


def broadcast_nonces(path: Path, sender: str) -> list[int]:
    """The CREATE/CALL nonces of one sender, in broadcast order."""
    data = read_json(path)
    if not data:
        fail(f"missing broadcast {path} - cannot prove the deployment started from nonce 0")
    nonces: list[int] = []
    for tx in data.get("transactions", []):
        transaction = tx.get("transaction") or {}
        if str(transaction.get("from", "")).lower() != sender.lower():
            continue
        raw = transaction.get("nonce")
        if raw is None:
            fail(f"{path} has a transaction without a nonce; cannot prove deployment freshness")
        nonces.append(int(raw, 16) if isinstance(raw, str) else int(raw))
    if not nonces:
        fail(f"{path} has no transaction from deployer {sender}")
    return nonces


def assert_fresh_deployment(libraries_path: Path, deploy_path: Path, deployer: str) -> None:
    """Reject an export whose broadcasts did not start at CREATE nonce 0.

    Addresses are CREATE(deployer, nonce) results, so a deployment that started on a used chain is
    not reproducible and must never become the committed address book. The libraries run is first
    (nonces 0..n-1); the main deployment must continue immediately after it. This is derived from
    the broadcast files themselves, not from a hardcoded nonce.
    """
    library_nonces = broadcast_nonces(libraries_path, deployer)
    deploy_nonces = broadcast_nonces(deploy_path, deployer)

    if library_nonces[0] != 0:
        fail(
            f"deployment did not start from nonce 0: the first DeployLibraries transaction used "
            f"nonce {library_nonces[0]} ({libraries_path}).\n"
            "  This export comes from a used chain and its addresses are not reproducible. "
            "Re-run from scratch: make stop && make clean && make bootstrap"
        )
    expected = list(range(library_nonces[0], library_nonces[0] + len(library_nonces)))
    if library_nonces != expected:
        fail(f"DeployLibraries nonces are not contiguous: {library_nonces} (expected {expected})")

    first_deploy_nonce = library_nonces[-1] + 1
    if deploy_nonces[0] != first_deploy_nonce:
        fail(
            f"DeployLocal started at nonce {deploy_nonces[0]}, expected {first_deploy_nonce} right "
            f"after the {len(library_nonces)} linked libraries.\n"
            "  The address book would not match a clean `make bootstrap`. "
            "Re-run: make stop && make clean && make bootstrap"
        )
    expected_deploy = list(range(deploy_nonces[0], deploy_nonces[0] + len(deploy_nonces)))
    if deploy_nonces != expected_deploy:
        fail(f"DeployLocal nonces are not contiguous: {deploy_nonces} (expected {expected_deploy})")

    print(
        f"deployment nonces: libraries {library_nonces[0]}..{library_nonces[-1]}, "
        f"deploy {deploy_nonces[0]}..{deploy_nonces[-1]} (fresh chain)"
    )


def load_abi(path: Path) -> list:
    data = read_json(path)
    if data is None:
        fail(f"missing deployment ABI artifact: {path}. Check the deployment build and DEX artifacts.")
    abi = data.get("abi")
    if not isinstance(abi, list) or not abi:
        fail(f"{path} has no top-level abi array")
    return abi


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git_bytes(repo: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "--no-optional-locks", "-C", str(repo), *args], capture_output=True)
    if result.returncode:
        fail(f"cannot record deployment sources in {repo}: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def git_source(repo: Path, *paths: str) -> dict:
    top = Path(os.fsdecode(git_bytes(repo, "rev-parse", "--show-toplevel").rstrip(b"\n")))
    if repo.resolve() != top.resolve():
        fail(f"expected a Git checkout at {repo}")
    commit = git_bytes(repo, "rev-parse", "HEAD").decode().strip()
    status = git_bytes(
        repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none", "--", *paths
    )
    if not status:
        return {"kind": "commit", "commit": commit}

    fingerprint = hashlib.sha256(status)
    fingerprint.update(git_bytes(repo, "diff", "--no-ext-diff", "--binary", "--submodule=diff", commit, "--", *paths))
    untracked = git_bytes(repo, "ls-files", "--others", "--exclude-standard", "-z", "--", *paths)
    for relative in untracked.split(b"\0")[:-1]:
        path = repo / os.fsdecode(relative)
        data = os.fsencode(os.readlink(path)) if path.is_symlink() else path.read_bytes()
        fingerprint.update(relative + b"\0" + hashlib.sha256(data).digest())
    return {"kind": "working-tree", "baseCommit": commit, "sha256": fingerprint.hexdigest()}


def build_sources() -> dict:
    repos = {name: git_source(ROOT / SIBLINGS_PREFIX / name, ".") for name in SOURCE_REPOS}
    # Generated exports can advance independently of the Anvil files used to deploy.
    repos["anvil"] = git_source(ROOT, ".", ":(exclude)export")
    return {
        "version": 1,
        "repos": repos,
        "dexArtifactSha256": {
            name: sha256((DEX_BUILD / path).read_bytes()) for name, path in DEX_ABI_SOURCES.items()
        },
    }


def deployment_broadcasts(chain_id: int) -> dict[str, Path]:
    return {
        "libraries": BROADCAST_DIR / "DeployLibraries.s.sol" / str(chain_id) / "runLibraries-latest.json",
        "deploy": BROADCAST_DIR / "DeployLocal.s.sol" / str(chain_id) / "runLocal-latest.json",
    }


def broadcast_hashes(chain_id: int) -> dict[str, str]:
    return {name: sha256(path.read_bytes()) for name, path in deployment_broadcasts(chain_id).items()}


def deployment_inputs_path() -> Path:
    path = os.environ.get("DEPLOYMENT_INPUTS_FILE")
    if not path:
        fail("deployment input record path is missing. Run `make export` through the matching port.")
    return Path(path)


def load_deployment_inputs(chain_id: int, profile: str) -> dict:
    inputs = read_json(deployment_inputs_path())
    if (
        not inputs
        or inputs.get("profile") != profile
        or not inputs.get("metadata")
        or not inputs.get("snapshotSha256")
        or inputs.get("broadcastSha256") != broadcast_hashes(chain_id)
    ):
        fail("deployment input record is missing or does not match the broadcasts. Run `make bootstrap` on a fresh chain.")
    return inputs


def write_deployment_inputs(inputs: dict) -> None:
    path = deployment_inputs_path()
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(inputs, separators=(",", ":")) + "\n")
    temporary.replace(path)


def checked_snapshot(inputs: dict) -> bytes:
    data = snapshot_bytes()
    if sha256(data) != inputs["snapshotSha256"]:
        fail("airdrop snapshot differs from the deployment record. Restore the original fixture or bootstrap again.")
    return data


def record_deployment(chain_id: int, profile: str) -> None:
    sources = json.load(sys.stdin)
    if sources != build_sources():
        fail("deployment sources changed after `make libraries`. Bootstrap again on a fresh chain.")
    inputs = {
        "profile": profile,
        "broadcastSha256": broadcast_hashes(chain_id),
        "sources": sources,
        "abis": {name: load_abi(path) for name, path in ABI_SOURCES.items()},
        "metadata": profile_metadata(profile),
        # DeployLocal checked the bytes it read against this digest before sending transactions.
        "snapshotSha256": os.environ["AIRDROP_SNAPSHOT_SHA256"].removeprefix("0x"),
    }
    write_deployment_inputs(inputs)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--capture-sources", action="store_true")
    mode.add_argument("--record-deployment", type=int, metavar="CHAIN_ID")
    mode.add_argument("--check-seed-snapshot", type=int, metavar="CHAIN_ID")
    mode.add_argument("--record-seed", type=int, metavar="CHAIN_ID")
    mode.add_argument("--code-bindings", metavar="DEPLOYMENT_JSON")
    args = parser.parse_args()
    profile = os.environ.get("PROFILE") or "anvil31337_dev"
    if args.capture_sources:
        print(json.dumps(build_sources(), sort_keys=True))
        return 0
    if args.record_deployment is not None:
        record_deployment(args.record_deployment, profile)
        return 0
    if args.check_seed_snapshot is not None:
        inputs = load_deployment_inputs(args.check_seed_snapshot, profile)
        checked_snapshot(inputs)
        print(f"0x{inputs['snapshotSha256']}")
        return 0
    if args.record_seed is not None:
        inputs = load_deployment_inputs(args.record_seed, profile)
        if os.environ["AIRDROP_SNAPSHOT_SHA256"] != f"0x{inputs['snapshotSha256']}":
            fail("the deployment record changed during seeding. Run `make bootstrap` on a fresh chain.")
        inputs["metadata"]["params"].update(seed_counts())
        write_deployment_inputs(inputs)
        return 0
    if args.code_bindings is not None:
        path = Path(args.code_bindings)
        try:
            deployment = json.loads(path.read_text())
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            fail(f"cannot parse {path}: {exc}")
        try:
            bindings = validate_code_bindings(deployment)
        except ValueError as exc:
            fail(f"invalid deployment address table: {exc}")
        for name, address in bindings:
            print(f"{name}\t{address}")
        return 0

    deployments_dir = EXPORT_DIR / "deployments"
    abis_dir = EXPORT_DIR / "abis"
    airdrop_dir = EXPORT_DIR / "airdrop"

    addresses_path = deployments_dir / f"{profile}.addresses.json"
    addresses = read_json(addresses_path)
    if not addresses:
        fail(f"missing {addresses_path} - run `make deploy` first")
    chain_id = int(addresses.pop("chainId"))
    expected_address_keys = {key for key, _ in CONTRACTS.values()}
    actual_address_keys = set(addresses)
    if actual_address_keys != expected_address_keys:
        missing = sorted(expected_address_keys - actual_address_keys)
        unexpected = sorted(actual_address_keys - expected_address_keys)
        fail(
            f"{addresses_path} has an unexpected address-key set; "
            f"missing={missing}, unexpected={unexpected}. Run a fresh deployment and export."
        )
    inputs = load_deployment_inputs(chain_id, profile)
    metadata = inputs["metadata"]
    abi_texts = {name: json.dumps(abi, indent=2) + "\n" for name, abi in inputs["abis"].items()}
    snapshot_data = checked_snapshot(inputs)
    snapshot = json.loads(snapshot_data)

    libraries_path = EXPORT_DIR / "libraries.json"
    libraries = read_json(libraries_path) or {}
    if libraries.pop("chainId", None) != chain_id or not libraries:
        fail(f"{libraries_path} has no linked libraries for this chain. Run `make libraries` for this port first.")
    if set(libraries) != set(LINKED_LIBRARIES):
        fail(
            f"{libraries_path} has an unexpected library set: found={sorted(libraries)}, "
            f"expected={sorted(LINKED_LIBRARIES)}"
        )
    library_keys = {
        name: library_address_key(name)
        for name in LINKED_LIBRARIES
    }
    blocks: dict[str, int] = {}

    # Multicall3 is published outside the forge broadcast (upstream pre-signed transaction), so its
    # block comes from the receipt recorded by script/local.sh.
    multicall3_info = read_json(deployments_dir / f"{profile}.multicall3.json")
    if multicall3_info:
        blocks[multicall3_info["address"].lower()] = int(multicall3_info["blockNumber"])

    broadcasts = deployment_broadcasts(chain_id)
    libraries_broadcast = broadcasts["libraries"]
    deploy_broadcast = broadcasts["deploy"]
    blocks.update(broadcast_blocks(libraries_broadcast))
    deploy_blocks = broadcast_blocks(deploy_broadcast)
    blocks.update(deploy_blocks)
    deploy_block = max(deploy_blocks.values()) if deploy_blocks else 0

    deployer = deployer_from_broadcast(deploy_broadcast)
    assert_fresh_deployment(libraries_broadcast, deploy_broadcast, deployer)

    # ---- addresses: flat map in the org's UPPER_SNAKE convention, libraries included ----
    flat = dict(addresses)
    for name, key in library_keys.items():
        flat[key] = libraries[name]

    # ---- live-chain metadata: read the value, never assume it ----
    # RPC_URL is set by script/local.sh and follows a PORT override; the committed rpcUrl stays the
    # profile's canonical endpoint (see canonical_rpc_url). feeTo() is what the chain actually says:
    # the deployment passes feeToSetter = 0 to lock the protocol fee off, so a non-zero feeTo means
    # the chain does not match that intent and the export must show it (plus a warning) instead of
    # copying the factory address into the field.
    chain_rpc_url = os.environ.get("RPC_URL") or metadata["rpcUrl"]
    factory = flat["UNISWAP_V2_FACTORY_ADDRESS"]
    fee_to = cast_call_address(chain_rpc_url, factory, "feeTo()(address)")
    fee_to_setter = cast_call_address(chain_rpc_url, factory, "feeToSetter()(address)")
    if fee_to != ZERO_ADDRESS:
        print(
            f"warning: UniswapV2Factory.feeTo() is {fee_to}, not the zero address the deployment "
            f"locks in; exporting the on-chain value as-is",
            file=sys.stderr,
        )
    if fee_to_setter != ZERO_ADDRESS:
        print(
            f"warning: UniswapV2Factory.feeToSetter() is {fee_to_setter}; the profile's "
            f"FACTORY_FEE_TO_SETTER expects address(0) (protocol fee permanently off)",
            file=sys.stderr,
        )

    # ---- contracts: contract name -> {address, blockNumber, group} ----
    contracts = {}
    for name, (key, group) in CONTRACTS.items():
        if key not in flat:
            fail(f"address book has no {key} for contract {name}")
        address = flat[key]
        contracts[name] = {
            "address": address,
            "blockNumber": blocks.get(address.lower(), deploy_block),
            "group": group,
        }
    for name, key in library_keys.items():
        address = flat[key]
        contracts[name] = {
            "address": address,
            "blockNumber": blocks.get(address.lower(), deploy_block),
            "group": "action-library",
        }

    # The root token and its pair are created inside Launch's constructor (LOVE20Token + _ensurePair),
    # so neither has a transaction of its own: attribute both to the Launch deployment block.
    contracts["LOVE20Token"]["blockNumber"] = contracts["Launch"]["blockNumber"]
    contracts["UniswapV2Pair"]["blockNumber"] = contracts["Launch"]["blockNumber"]
    # GroupJoin deploys its relation registry in the same transaction.
    contracts["GroupMemberRelation"]["blockNumber"] = contracts["GroupJoin"]["blockNumber"]

    # AirdropDistributor state that is only knowable from the chain, read through core's single
    # `airdropInfo(token)` struct view (core@4200d35 collapsed the six per-token getters into it).
    # Field order: tokenAddress, merkleRoot, claimableFromRound, totalClaimedShare,
    # totalRemainingShare, totalClaimedAmount, remainingAmount, snapshotUri.
    # The genesis URI is supplied to core at construction; read its actual on-chain value.
    airdrop_distributor = flat["AIRDROP_DISTRIBUTOR_ADDRESS"]
    genesis_token = flat["LOVE20_TOKEN_ADDRESS"]
    airdrop_info = cast_call_tuple(
        chain_rpc_url,
        airdrop_distributor,
        "airdropInfo(address)((address,bytes32,uint256,uint256,uint256,uint256,uint256,string))",
        genesis_token,
    )
    if len(airdrop_info) != 8:
        fail(f"AirdropDistributor.airdropInfo returned {len(airdrop_info)} fields, expected 8: {airdrop_info!r}")
    (
        info_token,
        onchain_merkle_root,
        claimable_from_round,
        total_claimed_share,
        total_remaining_share,
        total_claimed_amount,
        remaining_amount,
        onchain_snapshot_uri,
    ) = airdrop_info
    if str(info_token).lower() != genesis_token.lower():
        fail(f"AirdropDistributor.airdropInfo is for {info_token}, expected {genesis_token}")
    if str(onchain_merkle_root).lower() != str(snapshot["merkleRoot"]).lower():
        fail(
            f"AirdropDistributor.airdropInfo.merkleRoot {onchain_merkle_root} does not match the "
            f"fixture root {snapshot['merkleRoot']}"
        )
    try:
        claimable_from_round = int(claimable_from_round)
        total_claimed_share = int(total_claimed_share)
        total_remaining_share = int(total_remaining_share)
        total_claimed_amount = int(total_claimed_amount)
        remaining_amount = int(remaining_amount)
    except (TypeError, ValueError):
        fail(f"AirdropDistributor.airdropInfo returned a non-integer numeric field: {airdrop_info!r}")
    onchain_snapshot_uri = str(onchain_snapshot_uri)

    deployment = {
        "network": profile,
        "chainId": chain_id,
        "rpcUrl": metadata["rpcUrl"],
        "deployer": deployer,
        "deployBlock": deploy_block,
        "contracts": contracts,
        "addresses": flat,
        "libraries": libraries,
        "uniswapV2": {
            "factory": factory,
            "router02": flat["UNISWAP_V2_ROUTER02_ADDRESS"],
            "weth": flat["WETH_ADDRESS"],
            "pair": flat["UNISWAP_V2_PAIR_ADDRESS"],
            # Queried above from factory.feeTo(); the deployment's feeToSetter = 0 lock is what
            # makes this the zero address, not an assumption baked into this script.
            "feeTo": fee_to,
            "pairInitCodeHash": "0x96e8ac4277198ff8b6f785478aa9a39f403cb768dd02cbee326c3e7da348845f",
        },
        "airdropDistributor": {
            "address": airdrop_distributor,
            "token": genesis_token,
            "merkleRoot": onchain_merkle_root,
            "totalShare": snapshot["totalShare"],
            "accountCount": snapshot["accountCount"],
            **metadata["airdrop"],
            # Chain state, not assumptions (see above). The new struct fields let the frontend show
            # claims and the distributor's remaining balance without a second call per token.
            "claimableFromRound": claimable_from_round,
            "totalClaimedShare": total_claimed_share,
            "totalRemainingShare": total_remaining_share,
            "totalClaimedAmount": total_claimed_amount,
            "remainingAmount": remaining_amount,
            "snapshotUri": onchain_snapshot_uri,
            # Where the snapshot lives in this repository's checkout, relative to the repo root:
            # `export/airdrop/<profile>.json` for the default port, and inside the overridden
            # export tree (`.anvil/<port>/export/airdrop/<profile>.json`) otherwise. It is not a
            # path in the frontend repo; the frontend bundles its own copy.
            "snapshotFile": f"{os.path.relpath(airdrop_dir, ROOT)}/{profile}.json",
        },
        "coreParams": metadata["coreParams"],
        "params": metadata["params"],
    }

    deployment["provenance"] = {
        **inputs["sources"],
        "abiSha256": {name: sha256(text.encode()) for name, text in abi_texts.items()},
    }
    deployments_dir.mkdir(parents=True, exist_ok=True)
    out_path = deployments_dir / f"{profile}.json"
    out_path.write_text(json.dumps(deployment, indent=2, sort_keys=True) + "\n")

    # ---- ABIs ----
    abis_dir.mkdir(parents=True, exist_ok=True)
    for stale_abi in abis_dir.glob("*.json"):
        if stale_abi.stem not in abi_texts:
            stale_abi.unlink()
    for name, text in abi_texts.items():
        (abis_dir / f"{name}.json").write_text(text)

    # ---- airdrop snapshot copy ----
    airdrop_dir.mkdir(parents=True, exist_ok=True)
    (airdrop_dir / f"{profile}.json").write_bytes(snapshot_data)

    print(f"wrote {os.path.relpath(out_path, ROOT)}")
    print(f"  chainId {chain_id}, deploy block {deploy_block}, {len(contracts)} contracts")
    print(f"wrote {len(abi_texts)} ABIs to {os.path.relpath(abis_dir, ROOT)}/")
    print(f"wrote {os.path.relpath(airdrop_dir, ROOT)}/{profile}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
