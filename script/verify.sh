#!/usr/bin/env bash
# Independent post-deployment verification.
#
# Contract checks use `cast call` / `cast code` against the live node - nothing is read back from the
# deployment scripts' own logs, so a script that lies cannot make this pass. The exact 39-entry
# address schema comes from the selected chain's export, which is what the frontend consumes. Each
# runtime bytecode read also produces a Keccak-256 fingerprint for the report.
#
# Writes the actual values to VERIFIED.md in the export and exits non-zero if anything fails.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PROFILE="${PROFILE:-anvil31337_dev}"
PARAMS_DIR="$ROOT/params/$PROFILE"
# shellcheck source=script/lib/params.sh
source "$ROOT/script/lib/params.sh"
# shellcheck source=script/lib/runtime-code.sh
source "$ROOT/script/lib/runtime-code.sh"
for f in network accounts dex multicall3 airdrop core action group-chat seed; do
    params_load "$PARAMS_DIR/$f.params"
done
RPC_URL="http://${ANVIL_HOST}:${ANVIL_PORT}"
if [ "$ANVIL_PORT" = "8545" ]; then
    EXPORT_DIR="${EXPORT_DIR:-$ROOT/export}"
    PORT_ARG=""
else
    EXPORT_DIR="${EXPORT_DIR:-$ROOT/.anvil/$ANVIL_PORT/export}"
    PORT_ARG=" PORT=$ANVIL_PORT"
fi
if [ "${PINNED:-0}" = "1" ]; then
    PINNED_ARG=" PINNED=1"
    SOURCE_MODE="PINNED=1（按 siblings.lock 选择固定依赖快照）"
else
    PINNED_ARG=""
    SOURCE_MODE="PINNED=0（按当前工作区构建）"
fi
JSON="$EXPORT_DIR/deployments/$PROFILE.json"
REPORT="$EXPORT_DIR/VERIFIED.md"
SNAPSHOT_ABS="$EXPORT_DIR/airdrop/$PROFILE.json"

FAILED=0
CHECKS=()

say() { printf '%s\n' "$*"; }

# check <label> <expected> <actual>
check() {
    local label="$1" expected="$2" actual="$3"
    if [ "$expected" = "$actual" ]; then
        CHECKS+=("| $label | \`$expected\` | \`$actual\` | PASS |")
        printf '  \033[0;32mPASS\033[0m %s = %s\n' "$label" "$actual"
    else
        CHECKS+=("| $label | \`$expected\` | \`$actual\` | **FAIL** |")
        printf '  \033[0;31mFAIL\033[0m %s: expected %s, got %s\n' "$label" "$expected" "$actual"
        FAILED=1
    fi
}

# gt <a> <b> -> 0 if a > b. Uses python for the comparison because a uint256 balance overflows the
# shell's 64-bit arithmetic (1e18 token amounts are routine here).
gt() { python3 -c "import sys;sys.exit(0 if int('$1') > int('$2') else 1)" 2>/dev/null; }

# check_gt <label> <lower bound> <actual>
check_gt() {
    local label="$1" bound="$2" actual="$3"
    if gt "$actual" "$bound"; then
        CHECKS+=("| $label | \`> $bound\` | \`$actual\` | PASS |")
        printf '  \033[0;32mPASS\033[0m %s = %s (> %s)\n' "$label" "$actual" "$bound"
    else
        CHECKS+=("| $label | \`> $bound\` | \`$actual\` | **FAIL** |")
        printf '  \033[0;31mFAIL\033[0m %s: expected > %s, got %s\n' "$label" "$bound" "$actual"
        FAILED=1
    fi
}

call() { cast call "$1" "$2" "${@:3}" --rpc-url "$RPC_URL" 2>/dev/null | awk '{print $1}'; }
json_addr() { python3 -c "import json;print(json.load(open('$JSON'))['addresses']['$1'])"; }
# json_path <key>... -> the value at that path in the export, one JSON token per line.
json_path() {
    python3 - "$JSON" "$@" <<'PY'
import json
import sys

node = json.load(open(sys.argv[1]))
for key in sys.argv[2:]:
    node = node[int(key)] if isinstance(node, list) else node[key]
print(json.dumps(node) if isinstance(node, (dict, list)) else node)
PY
}

[ -f "$JSON" ] || { echo "missing $JSON - run 'make export' first" >&2; exit 1; }

say ""
say "==> verify ($PROFILE @ $RPC_URL)"

# ------------------------------------------------------------------------------------------------
# 0. chain
# ------------------------------------------------------------------------------------------------
chain_id="$(cast chain-id --rpc-url "$RPC_URL")"
block_number="$(cast block-number --rpc-url "$RPC_URL")"
check "chain id" "$CHAIN_ID" "$chain_id"

CODE_BINDINGS=""
CODE_BINDINGS_OK=0
if code_bindings="$(python3 "$ROOT/script/export.py" --code-bindings "$JSON" 2>&1)"; then
    CODE_BINDINGS="$code_bindings"
    CODE_BINDINGS_OK=1
else
    FAILED=1
    printf '  \033[0;31mFAIL\033[0m deployment address table cannot be parsed as the 39-entry schema\n'
    printf '%s\n' "$code_bindings"
fi

TOKEN="$(json_addr LOVE20_TOKEN_ADDRESS)"
DISTRIBUTOR="$(json_addr AIRDROP_DISTRIBUTOR_ADDRESS)"
PHASE="$(json_addr PHASE_ADDRESS)"
LAUNCH="$(json_addr LAUNCH_ADDRESS)"
MEMBER_NFT="$(json_addr MEMBER_NFT_ADDRESS)"
STAKE="$(json_addr STAKE_ADDRESS)"
SUBMIT="$(json_addr SUBMIT_ADDRESS)"
VOTE="$(json_addr VOTE_ADDRESS)"
MINT="$(json_addr MINT_ADDRESS)"
LP_EXECUTOR="$(json_addr LP_EXECUTOR_ADDRESS)"
GROUP_JOIN="$(json_addr GROUP_JOIN_ADDRESS)"
GROUP_MEMBER_RELATION="$(json_addr GROUP_MEMBER_RELATION_ADDRESS)"
GROUP_ACTION_EXECUTOR="$(json_addr GROUP_ACTION_EXECUTOR_ADDRESS)"
GROUP_SERVICE_EXECUTOR="$(json_addr GROUP_SERVICE_EXECUTOR_ADDRESS)"
GROUP_ADMIN="$(json_addr GROUP_ADMIN_ADDRESS)"
GROUP_CHAT="$(json_addr GROUP_CHAT_ADDRESS)"
GOV_VOTED_BAN_SOURCE="$(json_addr GOV_VOTED_BAN_SOURCE_ADDRESS)"
TOKEN_MAIN_MANAGER="$(json_addr TOKEN_MAIN_MANAGER_ADDRESS)"
TOKEN_GOV_MANAGER="$(json_addr TOKEN_GOV_MANAGER_ADDRESS)"
GROUP_ACTION_MAIN_MANAGER="$(json_addr GROUP_ACTION_MAIN_MANAGER_ADDRESS)"
GROUP_ACTION_GOV_MANAGER="$(json_addr GROUP_ACTION_GOV_MANAGER_ADDRESS)"
WETH="$(json_addr WETH_ADDRESS)"
FACTORY="$(json_addr UNISWAP_V2_FACTORY_ADDRESS)"
ROUTER="$(json_addr UNISWAP_V2_ROUTER02_ADDRESS)"
PAIR="$(json_addr UNISWAP_V2_PAIR_ADDRESS)"
MULTICALL3="$(json_addr MULTICALL3_ADDRESS)"

# ------------------------------------------------------------------------------------------------
# 1. code at every exported address
# ------------------------------------------------------------------------------------------------
say "  -- code at every exported address --"
EXPECTED_CODE_ROWS=39
CODE_ROWS=()
CODE_FAILURES=0
if [ "$CODE_BINDINGS_OK" -eq 1 ]; then
    while IFS=$'\t' read -r name address; do
        if evidence="$(runtime_code_evidence "$address" 2>/dev/null)"; then
            IFS=$'\t' read -r size digest <<<"$evidence"
            CODE_ROWS+=("| $name | \`$address\` | $size | \`$digest\` | PASS |")
        else
            CODE_ROWS+=("| $name | \`$address\` | n/a | n/a | **FAIL** |")
            FAILED=1
            CODE_FAILURES=$((CODE_FAILURES + 1))
            printf '  \033[0;31mFAIL\033[0m no valid runtime code evidence at %s (%s)\n' \
                "$address" "$name"
        fi
    done <<<"$CODE_BINDINGS"
else
    CODE_ROWS=("| deployment address table | \`$JSON\` | n/a | n/a | **FAIL** |")
fi
CODE_COUNT_OK=0
if [ "$CODE_BINDINGS_OK" -eq 1 ]; then
    CODE_COUNT_OK=1
    if [ "${#CODE_ROWS[@]}" -ne "$EXPECTED_CODE_ROWS" ]; then
        CODE_COUNT_OK=0
        FAILED=1
        printf '  \033[0;31mFAIL\033[0m expected %s exported addresses, found %s\n' \
            "$EXPECTED_CODE_ROWS" "${#CODE_ROWS[@]}"
    fi
fi
VALID_CODE_ROWS=0
if [ "$CODE_BINDINGS_OK" -eq 1 ]; then
    VALID_CODE_ROWS=$(( ${#CODE_ROWS[@]} - CODE_FAILURES ))
fi
if [ "$CODE_FAILURES" -eq 0 ] && [ "$CODE_COUNT_OK" -eq 1 ]; then
    printf '  \033[0;32mPASS\033[0m valid runtime code and Keccak-256 for all %s exported addresses\n' \
        "${#CODE_ROWS[@]}"
elif [ "$CODE_FAILURES" -gt 0 ]; then
    printf '  \033[0;31mFAIL\033[0m runtime code evidence failed for %s of %s exported addresses\n' \
        "$CODE_FAILURES" "${#CODE_ROWS[@]}"
fi

# ------------------------------------------------------------------------------------------------
# 2. dex wiring
# ------------------------------------------------------------------------------------------------
check "UniswapV2Router02.factory()" "$FACTORY" "$(call "$ROUTER" 'factory()(address)')"
check "UniswapV2Router02.WETH()" "$WETH" "$(call "$ROUTER" 'WETH()(address)')"
check "UniswapV2Factory.feeTo()" "0x0000000000000000000000000000000000000000" "$(call "$FACTORY" 'feeTo()(address)')"
check "UniswapV2Factory.feeToSetter()" "0x0000000000000000000000000000000000000000" "$(call "$FACTORY" 'feeToSetter()(address)')"
pair_token0="$(call "$PAIR" 'token0()(address)')"
pair_token1="$(call "$PAIR" 'token1()(address)')"
if [ "$pair_token0" = "$WETH" ]; then pair_side="token0"; else pair_side="token1"; fi
check "UniswapV2Pair has WETH as $pair_side" "$WETH" "$( [ "$pair_token0" = "$WETH" ] && echo "$pair_token0" || echo "$pair_token1" )"

# ------------------------------------------------------------------------------------------------
# 3. core wiring
# ------------------------------------------------------------------------------------------------
check "LOVE20Token.MINTER()" "$MINT" "$(call "$TOKEN" 'MINTER()(address)')"
check "LOVE20Token.PARENT_TOKEN_ADDRESS()" "$WETH" "$(call "$TOKEN" 'PARENT_TOKEN_ADDRESS()(address)')"
check "LOVE20Token.symbol()" "$TOKEN_SYMBOL" "$(call "$TOKEN" 'symbol()(string)' | tr -d '\"')"
check "LOVE20Token.name()" "$TOKEN_NAME" "$(call "$TOKEN" 'name()(string)' | tr -d '\"')"
check "LOVE20Token.MAX_SUPPLY()" "$MAX_SUPPLY" "$(call "$TOKEN" 'MAX_SUPPLY()(uint256)')"
check "Launch.FIRST_TOKEN_ADDRESS()" "$TOKEN" "$(call "$LAUNCH" 'FIRST_TOKEN_ADDRESS()(address)')"
check "Launch.distributorByTokenAddress(LOVE20_TOKEN_ADDRESS)" "$DISTRIBUTOR" \
    "$(call "$LAUNCH" 'distributorByTokenAddress(address)(address)' "$TOKEN")"
check "Launch.MINT_ADDRESS()" "$MINT" "$(call "$LAUNCH" 'MINT_ADDRESS()(address)')"
check "Launch.MEMBER_NFT_ADDRESS()" "$MEMBER_NFT" "$(call "$LAUNCH" 'MEMBER_NFT_ADDRESS()(address)')"
check "Launch.ROOT_PARENT_TOKEN_ADDRESS()" "$WETH" "$(call "$LAUNCH" 'ROOT_PARENT_TOKEN_ADDRESS()(address)')"
check "Launch.PAIR_FACTORY_ADDRESS()" "$FACTORY" "$(call "$LAUNCH" 'PAIR_FACTORY_ADDRESS()(address)')"
check "Stake.VOTE_ADDRESS()" "$VOTE" "$(call "$STAKE" 'VOTE_ADDRESS()(address)')"
check "Stake.LAUNCH_ADDRESS()" "$LAUNCH" "$(call "$STAKE" 'LAUNCH_ADDRESS()(address)')"
check "Stake.ROUTER_ADDRESS()" "$ROUTER" "$(call "$STAKE" 'ROUTER_ADDRESS()(address)')"
check "Stake.PAIR_FACTORY_ADDRESS()" "$FACTORY" "$(call "$STAKE" 'PAIR_FACTORY_ADDRESS()(address)')"
check "Vote.SUBMIT_ADDRESS()" "$SUBMIT" "$(call "$VOTE" 'SUBMIT_ADDRESS()(address)')"
check "Vote.STAKE_ADDRESS()" "$STAKE" "$(call "$VOTE" 'STAKE_ADDRESS()(address)')"
check "Submit.STAKE_ADDRESS()" "$STAKE" "$(call "$SUBMIT" 'STAKE_ADDRESS()(address)')"
check "Mint.MEMBER_NFT_ADDRESS()" "$MEMBER_NFT" "$(call "$MINT" 'MEMBER_NFT_ADDRESS()(address)')"
check "AirdropDistributor.LAUNCH_ADDRESS()" "$LAUNCH" "$(call "$DISTRIBUTOR" 'LAUNCH_ADDRESS()(address)')"
check "AirdropDistributor.PHASE_ADDRESS()" "$PHASE" "$(call "$DISTRIBUTOR" 'PHASE_ADDRESS()(address)')"
check "LpExecutor.MINT_ADDRESS()" "$MINT" "$(call "$LP_EXECUTOR" 'MINT_ADDRESS()(address)')"
check "LpExecutor.SUBMIT_ADDRESS()" "$SUBMIT" "$(call "$LP_EXECUTOR" 'SUBMIT_ADDRESS()(address)')"
check "LpExecutor.VOTE_ADDRESS()" "$VOTE" "$(call "$LP_EXECUTOR" 'VOTE_ADDRESS()(address)')"
check "LpExecutor.STAKE_ADDRESS()" "$STAKE" "$(call "$LP_EXECUTOR" 'STAKE_ADDRESS()(address)')"
check "LpExecutor.MEMBER_NFT_ADDRESS()" "$MEMBER_NFT" "$(call "$LP_EXECUTOR" 'MEMBER_NFT_ADDRESS()(address)')"
check "LpExecutor.PHASE_ADDRESS()" "$PHASE" "$(call "$LP_EXECUTOR" 'PHASE_ADDRESS()(address)')"
check "LpExecutor.PAIR_FACTORY_ADDRESS()" "$FACTORY" "$(call "$LP_EXECUTOR" 'PAIR_FACTORY_ADDRESS()(address)')"
check "GroupJoin.GROUP_MANAGER_ADDRESS()" "$(json_addr GROUP_MANAGER_ADDRESS)" \
    "$(call "$GROUP_JOIN" 'GROUP_MANAGER_ADDRESS()(address)')"
check "GroupMemberRelation.GROUP_JOIN_ADDRESS()" "$GROUP_JOIN" \
    "$(call "$GROUP_MEMBER_RELATION" 'GROUP_JOIN_ADDRESS()(address)')"
check "GroupJoin.GROUP_MEMBER_RELATION_ADDRESS()" "$GROUP_MEMBER_RELATION" \
    "$(call "$GROUP_JOIN" 'GROUP_MEMBER_RELATION_ADDRESS()(address)')"
check "GroupJoin.SUBMIT_ADDRESS()" "$SUBMIT" "$(call "$GROUP_JOIN" 'SUBMIT_ADDRESS()(address)')"
check "GroupJoin.MEMBER_NFT_ADDRESS()" "$MEMBER_NFT" "$(call "$GROUP_JOIN" 'MEMBER_NFT_ADDRESS()(address)')"
check "GroupJoin.PHASE_ADDRESS()" "$PHASE" "$(call "$GROUP_JOIN" 'PHASE_ADDRESS()(address)')"
check "GroupActionExecutor.GROUP_JOIN_ADDRESS()" "$GROUP_JOIN" \
    "$(call "$GROUP_ACTION_EXECUTOR" 'GROUP_JOIN_ADDRESS()(address)')"
check "GroupActionExecutor.MINT_ADDRESS()" "$MINT" \
    "$(call "$GROUP_ACTION_EXECUTOR" 'MINT_ADDRESS()(address)')"
check "GroupActionExecutor.SUBMIT_ADDRESS()" "$SUBMIT" \
    "$(call "$GROUP_ACTION_EXECUTOR" 'SUBMIT_ADDRESS()(address)')"
check "GroupActionExecutor.VOTE_ADDRESS()" "$VOTE" \
    "$(call "$GROUP_ACTION_EXECUTOR" 'VOTE_ADDRESS()(address)')"
check "GroupActionExecutor.STAKE_ADDRESS()" "$STAKE" \
    "$(call "$GROUP_ACTION_EXECUTOR" 'STAKE_ADDRESS()(address)')"
check "GroupActionExecutor.MEMBER_NFT_ADDRESS()" "$MEMBER_NFT" \
    "$(call "$GROUP_ACTION_EXECUTOR" 'MEMBER_NFT_ADDRESS()(address)')"
check "GroupActionExecutor.PHASE_ADDRESS()" "$PHASE" \
    "$(call "$GROUP_ACTION_EXECUTOR" 'PHASE_ADDRESS()(address)')"
check "GroupServiceExecutor.MINT_ADDRESS()" "$MINT" \
    "$(call "$GROUP_SERVICE_EXECUTOR" 'MINT_ADDRESS()(address)')"
check "GroupServiceExecutor.SUBMIT_ADDRESS()" "$SUBMIT" \
    "$(call "$GROUP_SERVICE_EXECUTOR" 'SUBMIT_ADDRESS()(address)')"
check "GroupServiceExecutor.VOTE_ADDRESS()" "$VOTE" \
    "$(call "$GROUP_SERVICE_EXECUTOR" 'VOTE_ADDRESS()(address)')"
check "GroupServiceExecutor.STAKE_ADDRESS()" "$STAKE" \
    "$(call "$GROUP_SERVICE_EXECUTOR" 'STAKE_ADDRESS()(address)')"
check "GroupServiceExecutor.MEMBER_NFT_ADDRESS()" "$MEMBER_NFT" \
    "$(call "$GROUP_SERVICE_EXECUTOR" 'MEMBER_NFT_ADDRESS()(address)')"
check "GroupServiceExecutor.PHASE_ADDRESS()" "$PHASE" \
    "$(call "$GROUP_SERVICE_EXECUTOR" 'PHASE_ADDRESS()(address)')"
check "GroupServiceExecutor.GROUP_ACTION_EXECUTOR_ADDRESS()" "$GROUP_ACTION_EXECUTOR" \
    "$(call "$GROUP_SERVICE_EXECUTOR" 'GROUP_ACTION_EXECUTOR_ADDRESS()(address)')"
check "GroupServiceExecutor.LAUNCH_ADDRESS()" "$LAUNCH" \
    "$(call "$GROUP_SERVICE_EXECUTOR" 'LAUNCH_ADDRESS()(address)')"
check "GroupChat.GROUP_ADDRESS()" "$MEMBER_NFT" "$(call "$GROUP_CHAT" 'GROUP_ADDRESS()(address)')"
check "GroupChat.GROUP_ADMIN_ADDRESS()" "$GROUP_ADMIN" "$(call "$GROUP_CHAT" 'GROUP_ADMIN_ADDRESS()(address)')"

check_manager() {
    local contract="$1" manager="$2"
    check "$contract.GROUP_CHAT_ADDRESS()" "$GROUP_CHAT" \
        "$(call "$manager" 'GROUP_CHAT_ADDRESS()(address)')"
    check "$contract.GROUP_ADDRESS()" "$MEMBER_NFT" \
        "$(call "$manager" 'GROUP_ADDRESS()(address)')"
    check "$contract.BAN_SOURCE_ADDRESS()" "$GOV_VOTED_BAN_SOURCE" \
        "$(call "$manager" 'BAN_SOURCE_ADDRESS()(address)')"
    check "$contract.BEFORE_POST_PLUGIN_ADDRESS()" "$GROUP_CHAT_BEFORE_POST_PLUGIN_ADDRESS" \
        "$(call "$manager" 'BEFORE_POST_PLUGIN_ADDRESS()(address)')"
    check "$contract.AFTER_POST_PLUGIN_ADDRESS()" "$GROUP_CHAT_AFTER_POST_PLUGIN_ADDRESS" \
        "$(call "$manager" 'AFTER_POST_PLUGIN_ADDRESS()(address)')"
    check "$contract.STAKE_ADDRESS()" "$STAKE" \
        "$(call "$manager" 'STAKE_ADDRESS()(address)')"
    check "$contract.LAUNCH_ADDRESS()" "$LAUNCH" \
        "$(call "$manager" 'LAUNCH_ADDRESS()(address)')"
    check "$contract.PHASE_ADDRESS()" "$PHASE" \
        "$(call "$manager" 'PHASE_ADDRESS()(address)')"
    check "$contract.VOTE_ADDRESS()" "$VOTE" \
        "$(call "$manager" 'VOTE_ADDRESS()(address)')"
}

check_manager "TokenMainManager" "$TOKEN_MAIN_MANAGER"
check_manager "TokenGovManager" "$TOKEN_GOV_MANAGER"
check_manager "GroupActionMainManager" "$GROUP_ACTION_MAIN_MANAGER"
check_manager "GroupActionGovManager" "$GROUP_ACTION_GOV_MANAGER"
for action_manager in "$GROUP_ACTION_MAIN_MANAGER" "$GROUP_ACTION_GOV_MANAGER"; do
    contract="GroupAction$( [ "$action_manager" = "$GROUP_ACTION_MAIN_MANAGER" ] && echo Main || echo Gov )Manager"
    check "$contract.RECENT_ROUNDS()" "$GROUP_CHAT_ACTION_RECENT_ROUNDS" \
        "$(call "$action_manager" 'RECENT_ROUNDS()(uint256)')"
    check "$contract.SUBMIT_ADDRESS()" "$SUBMIT" \
        "$(call "$action_manager" 'SUBMIT_ADDRESS()(address)')"
done

# ------------------------------------------------------------------------------------------------
# 4. Phase timing and governance thresholds
# ------------------------------------------------------------------------------------------------
current_phase="$(call "$PHASE" 'currentPhase()(uint256)')"
check_gt "Phase.currentPhase()" "0" "$current_phase"
check "Phase.ORIGIN_PHASE_BLOCKS()" "$PHASE_ORIGIN_PHASE_BLOCKS" "$(call "$PHASE" 'ORIGIN_PHASE_BLOCKS()(uint256)')"
check "Phase.TARGET_SECONDS()" "$PHASE_TARGET_SECONDS" "$(call "$PHASE" 'TARGET_SECONDS()(uint256)')"
check "Submit.SUBMIT_MIN_RATIO()" "$SUBMIT_MIN_RATIO" "$(call "$SUBMIT" 'SUBMIT_MIN_RATIO()(uint256)')"
check "Mint.PROPOSAL_REWARD_MIN_VOTE_RATIO()" "$PROPOSAL_REWARD_MIN_VOTE_RATIO" \
    "$(call "$MINT" 'PROPOSAL_REWARD_MIN_VOTE_RATIO()(uint256)')"
check "GroupChat.currentPhase()" "$current_phase" "$(call "$GROUP_CHAT" 'currentPhase()(uint256)')"

# ------------------------------------------------------------------------------------------------
# 4b. exported metadata is data the frontend trusts: it must describe THIS chain
# ------------------------------------------------------------------------------------------------
exported_deployer="$(json_path deployer)"
check "export.deployer == params deploy account" \
    "$(cast wallet address --mnemonic "$SEED_MNEMONIC" --mnemonic-index "$DEPLOY_ACCOUNT_INDEX")" \
    "$exported_deployer"
check_gt "exported deployer ETH balance" "0" "$(cast balance "$exported_deployer" --rpc-url "$RPC_URL")"

check "export.params.tokenName" "$(call "$TOKEN" 'name()(string)' | tr -d '\"')" "$(json_path params tokenName)"
check "export.params.tokenSymbol" "$(call "$TOKEN" 'symbol()(string)' | tr -d '\"')" "$(json_path params tokenSymbol)"
check "export.params.phaseOriginBlocks" "$(call "$PHASE" 'ORIGIN_BLOCKS()(uint256)')" \
    "$(json_path params phaseOriginBlocks)"
check "export.params.phaseOriginPhaseBlocks" "$(call "$PHASE" 'ORIGIN_PHASE_BLOCKS()(uint256)')" \
    "$(json_path params phaseOriginPhaseBlocks)"
check "export.params.phaseTargetSeconds" "$(call "$PHASE" 'TARGET_SECONDS()(uint256)')" \
    "$(json_path params phaseTargetSeconds)"
check "export.params.seedAccountCount" "$SEED_ACCOUNT_COUNT" "$(json_path params seedAccountCount)"
check "export.params.seedMemberCount" "$SEED_MEMBER_COUNT" "$(json_path params seedMemberCount)"
check "export.uniswapV2.factory" "$FACTORY" "$(json_path uniswapV2 factory)"
check "export.uniswapV2.feeTo" "$(call "$FACTORY" 'feeTo()(address)')" "$(json_path uniswapV2 feeTo)"

# ------------------------------------------------------------------------------------------------
# 5. seeded state: identities, balances, liquidity, airdrop
# ------------------------------------------------------------------------------------------------
SEED_ACCOUNTS=$(python3 - <<'PY'
import subprocess
mnemonic = __import__("os").environ["SEED_MNEMONIC"]
start = int(__import__("os").environ["SEED_ACCOUNT_START_INDEX"])
count = int(__import__("os").environ["SEED_MEMBER_COUNT"])
for i in range(start, start + count):
    out = subprocess.run(["cast", "wallet", "address", "--mnemonic", mnemonic, "--mnemonic-index", str(i)],
                         capture_output=True, text=True, check=True)
    print(out.stdout.strip())
PY
)
first_seed="$(echo "$SEED_ACCOUNTS" | head -1)"
check_gt "MemberNFT.balanceOf(seed[0])" "0" "$(call "$MEMBER_NFT" 'balanceOf(address)(uint256)' "$first_seed")"
check_gt "MemberNFT.totalSupply()" "1" "$(call "$MEMBER_NFT" 'totalSupply()(uint256)')"
check_gt "LOVE20Token.balanceOf(seed[0])" "0" "$(call "$TOKEN" 'balanceOf(address)(uint256)' "$first_seed")"
check_gt "LOVE20Token.balanceOf(AirdropDistributor)" "0" "$(call "$TOKEN" 'balanceOf(address)(uint256)' "$DISTRIBUTOR")"

r0="$(cast call "$PAIR" 'getReserves()(uint112,uint112,uint32)' --rpc-url "$RPC_URL" | sed -n '1p' | awk '{print $1}')"
r1="$(cast call "$PAIR" 'getReserves()(uint112,uint112,uint32)' --rpc-url "$RPC_URL" | sed -n '2p' | awk '{print $1}')"
check_gt "UniswapV2Pair reserve0" "0" "${r0:-0}"
check_gt "UniswapV2Pair reserve1" "0" "${r1:-0}"
check_gt "UniswapV2Pair LP held by Stake" "0" "$(call "$PAIR" 'balanceOf(address)(uint256)' "$STAKE")"
stake_shares="$(call "$STAKE" 'totalStake(address)(uint256,uint256,uint256,uint256,uint256,uint256,uint256,uint256)' "$TOKEN" | head -1)"
check_gt "Stake.totalLiquidityShares" "0" "$stake_shares"

# --- AirdropDistributor: one airdropInfo() tuple covers root, round, shares and amounts ---
# `--json` is required: without it `cast call` prints the already-decoded human tuple
# `(0x…, 0x…, 2, …)`, which a comma split would mis-read when snapshotUri contains a comma.
# Field order is AirdropInfo: tokenAddress, merkleRoot, claimableFromRound, totalClaimedShare,
# totalRemainingShare, totalClaimedAmount, remainingAmount, snapshotUri.
AIRDROP_INFO_SIG='airdropInfo(address)((address,bytes32,uint256,uint256,uint256,uint256,uint256,string))'
airdrop_info_json="$(cast call "$DISTRIBUTOR" "$AIRDROP_INFO_SIG" "$TOKEN" --rpc-url "$RPC_URL" --json 2>/dev/null || true)"
airdrop_field() {
    [ -n "$airdrop_info_json" ] || { echo ""; return 0; }
    printf '%s' "$airdrop_info_json" \
        | python3 -c "import json,sys;print(json.load(sys.stdin)[0][$1])" 2>/dev/null || echo ""
}
info_token="$(airdrop_field 0)"
merkle_root="$(airdrop_field 1)"
claimable_from_round="$(airdrop_field 2)"
total_claimed_share="$(airdrop_field 3)"
total_remaining_share="$(airdrop_field 4)"
total_claimed_amount="$(airdrop_field 5)"
remaining_amount="$(airdrop_field 6)"
snapshot_uri="$(airdrop_field 7)"

check "AirdropDistributor.airdropInfo.tokenAddress" \
    "$(printf '%s' "$TOKEN" | tr 'A-Z' 'a-z')" "$(printf '%s' "$info_token" | tr 'A-Z' 'a-z')"
fixture_root="$(python3 -c "import json;print(json.load(open('$SNAPSHOT_ABS'))['merkleRoot'])")"
fixture_total="$(python3 -c "import json;print(int(json.load(open('$SNAPSHOT_ABS'))['totalShare']))")"
check "AirdropDistributor.airdropInfo.merkleRoot == params GENESIS_AIRDROP_MERKLE_ROOT" \
    "$GENESIS_AIRDROP_MERKLE_ROOT" "$merkle_root"
check "AirdropDistributor.airdropInfo.merkleRoot == fixture root" "$fixture_root" "$merkle_root"
check "AirdropDistributor.TOTAL_SHARE == fixture totalShare" \
    "$fixture_total" "$(call "$DISTRIBUTOR" 'TOTAL_SHARE()(uint256)')"

# The genesis claim start is the absolute protocol phase configured in core.params. The deployment
# asserts it is at least the round at construction; compare the stored value with that configuration.
check "AirdropDistributor.airdropInfo.claimableFromRound" "$GENESIS_AIRDROP_CLAIMABLE_FROM_ROUND" "$claimable_from_round"
check_gt "AirdropDistributor claim round reached by now" "$(( GENESIS_AIRDROP_CLAIMABLE_FROM_ROUND - 1 ))" "$current_phase"

# The seed claims the first SEED_MEMBER_COUNT entries; shares are equal, so each payout is exactly
# launchAmount * share / TOTAL_SHARE (balance and remaining share shrink by the same ratio).
first_share="$(python3 -c "import json;print(json.load(open('$SNAPSHOT_ABS'))['entries'][0]['share'])")"
expected_claim_amount="$(python3 -c "print(int('$LAUNCH_AMOUNT') * int('$first_share') // int('$TOTAL_SHARE'))")"
check "AirdropDistributor.claimedAmount(seed[0])" "$expected_claim_amount" \
    "$(call "$DISTRIBUTOR" 'claimedAmount(address,address)(uint256)' "$TOKEN" "$first_seed")"
check "AirdropDistributor.isClaimed(seed[0])" "true" \
    "$(call "$DISTRIBUTOR" 'isClaimed(address,address)(bool)' "$TOKEN" "$first_seed")"

expected_claimed_share="$(python3 -c "print(int('$first_share') * int('$SEED_MEMBER_COUNT'))")"
expected_remaining_share="$(python3 -c "print(int('$TOTAL_SHARE') - int('$expected_claimed_share'))")"
expected_balance="$(python3 -c "print(int('$LAUNCH_AMOUNT') - int('$expected_claim_amount') * int('$SEED_MEMBER_COUNT'))")"
expected_claimed_amount="$(python3 -c "print(int('$expected_claim_amount') * int('$SEED_MEMBER_COUNT'))")"
check "AirdropDistributor.airdropInfo.totalClaimedShare" "$expected_claimed_share" "$total_claimed_share"
check "AirdropDistributor.airdropInfo.totalRemainingShare" "$expected_remaining_share" "$total_remaining_share"
check "AirdropDistributor.airdropInfo.totalClaimedAmount" "$expected_claimed_amount" "$total_claimed_amount"
check "AirdropDistributor.airdropInfo.remainingAmount" "$expected_balance" "$remaining_amount"
check "AirdropDistributor.airdropInfo.remainingAmount == token balance" \
    "$(call "$TOKEN" 'balanceOf(address)(uint256)' "$DISTRIBUTOR")" "$remaining_amount"
check "LOVE20Token.balanceOf(AirdropDistributor)" "$expected_balance" \
    "$(call "$TOKEN" 'balanceOf(address)(uint256)' "$DISTRIBUTOR")"

check "AirdropDistributor.airdropInfo.snapshotUri" "$GENESIS_AIRDROP_SNAPSHOT_URI" "$snapshot_uri"

# The exported metadata is what the frontend consumes; make sure the new struct fields made it there.
check "export.airdropDistributor.merkleRoot" "$merkle_root" "$(json_path airdropDistributor merkleRoot)"
check "export.airdropDistributor.claimableFromRound" "$claimable_from_round" \
    "$(json_path airdropDistributor claimableFromRound)"
check "export.airdropDistributor.totalClaimedShare" "$total_claimed_share" \
    "$(json_path airdropDistributor totalClaimedShare)"
check "export.airdropDistributor.totalRemainingShare" "$total_remaining_share" \
    "$(json_path airdropDistributor totalRemainingShare)"
check "export.airdropDistributor.totalClaimedAmount" "$total_claimed_amount" \
    "$(json_path airdropDistributor totalClaimedAmount)"
check "export.airdropDistributor.remainingAmount" "$remaining_amount" \
    "$(json_path airdropDistributor remainingAmount)"
check "export.airdropDistributor.snapshotUri" "$snapshot_uri" "$(json_path airdropDistributor snapshotUri)"

# claimableAmount for a fixture entry that has NOT claimed (the seed only claims the first
# SEED_MEMBER_COUNT entries), plus the unclaimed/claimed state of a seeded one.
UNCLAIMED_INDEX="$(python3 -c "import json;print(len(json.load(open('$SNAPSHOT_ABS'))['entries'])-1)")"
read -r unclaimed_addr unclaimed_share < <(python3 -c "
import json
e=json.load(open('$SNAPSHOT_ABS'))['entries'][$UNCLAIMED_INDEX]
print(e['account'], e['share'])")
unclaimed_proof_args=$(python3 -c "
import json
e=json.load(open('$SNAPSHOT_ABS'))['entries'][$UNCLAIMED_INDEX]
print('[' + ','.join(e['proof']) + ']')")
claimable="$(call "$DISTRIBUTOR" 'claimableAmount(address,address,uint256,bytes32[])(uint256)' \
    "$TOKEN" "$unclaimed_addr" "$unclaimed_share" "$unclaimed_proof_args")"
check "AirdropDistributor.claimableAmount(unclaimed fixture entry)" "$expected_claim_amount" "$claimable"

for account in $SEED_ACCOUNTS; do
    balance="$(cast balance "$account" --rpc-url "$RPC_URL")"
    if ! gt "$balance" "$SEED_ETH_PER_ACCOUNT" && [ "$balance" != "$SEED_ETH_PER_ACCOUNT" ]; then
        FAILED=1
        printf '  \033[0;31mFAIL\033[0m ETH balance of %s is %s (< %s)\n' "$account" "$balance" "$SEED_ETH_PER_ACCOUNT"
        CHECKS+=("| ETH balance of \`$account\` | \`>= $SEED_ETH_PER_ACCOUNT\` | \`$balance\` | **FAIL** |")
    else
        CHECKS+=("| ETH balance of \`$account\` | \`>= $SEED_ETH_PER_ACCOUNT\` | \`$balance\` | PASS |")
    fi
done
printf '  \033[0;32mPASS\033[0m %s 个初始账户的 ETH 余额 >= %s wei\n' \
    "$(echo "$SEED_ACCOUNTS" | wc -l | tr -d ' ')" "$SEED_ETH_PER_ACCOUNT"

check "Multicall3.getBlockNumber() > 0" "true" \
    "$(gt "$(call "$MULTICALL3" 'getBlockNumber()(uint256)')" 0 && echo true || echo false)"
# Executor round derivation now reads Phase directly. The six immutable Core bindings and
# GroupServiceExecutor's GroupAction dependency are checked above.

# ------------------------------------------------------------------------------------------------
# report
# ------------------------------------------------------------------------------------------------
{
    echo "# 验证报告 — $(printf '%s' "$PROFILE")"
    echo ""
    echo "由 \`make verify\`（\`script/verify.sh\`）生成，时间为 $(date -u '+%Y-%m-%dT%H:%M:%SZ')（UTC）。"
    echo "以下实时观测数据通过 \`cast call\` 或 \`cast code\` 从运行中的节点直接读取，"
    echo "未从部署日志复制。复现模式记录了本次验证调用所用的模式。历史部署的源码提交和指纹记录在部署 JSON 的"
    echo "\`provenance.repos\` 中。"
    echo ""
    echo "| 项目 | 值 |"
    echo "|---|---|"
    echo "| 链 ID | \`$chain_id\` |"
    echo "| RPC 地址 | \`$RPC_URL\` |"
    echo "| 验证时区块 | \`$block_number\` |"
    echo "| 当前阶段 | \`$current_phase\` |"
    echo "| 部署区块 | \`$(python3 -c "import json;print(json.load(open('$JSON'))['deployBlock'])")\` |"
    echo "| 复现模式 | $SOURCE_MODE |"
    echo "| 指纹覆盖合约数 | \`$VALID_CODE_ROWS/$EXPECTED_CODE_ROWS\` |"
    echo "| 结果 | $( [ "$FAILED" -eq 0 ] && echo '**全部检查通过**' || echo '**存在失败 — 请查看下表**') |"
    echo ""
    echo "## 地址（运行时代码指纹）"
    echo ""
    echo "| 合约 | 地址 | 代码大小（字节） | 运行时代码 Keccak-256 | 状态 |"
    echo "|---|---|---|---|---|"
    if [ "${#CODE_ROWS[@]}" -gt 0 ]; then
        printf '%s\n' "${CODE_ROWS[@]}"
    fi
    echo ""
    echo "每个指纹都是对节点通过 \`eth_getCode\`（\`cast code\`）返回的完整运行时代码计算 Keccak-256 得到的。"
    echo "该指纹用于识别已部署代码，不会与本地构建产物进行比较。"
    echo ""
    echo "## 检查结果"
    echo ""
    echo "| 检查项 | 预期值 | 实际值 | 状态 |"
    echo "|---|---|---|---|"
    for row in "${CHECKS[@]}"; do
        IFS='|' read -r _ label expected actual status <<<"$row"
        label="${label# }"
        label="${label% }"
        expected="${expected# }"
        expected="${expected% }"
        actual="${actual# }"
        actual="${actual% }"
        status="${status# }"
        status="${status% }"
        case "$label" in
            "chain id") label="链 ID" ;;
            "UniswapV2Pair has WETH as "*) label="交易对中的 WETH 代币位置" ;;
            "AirdropDistributor.airdropInfo.merkleRoot == params GENESIS_AIRDROP_MERKLE_ROOT") label="链上 Merkle Root 与部署参数一致" ;;
            "AirdropDistributor.airdropInfo.merkleRoot == fixture root") label="链上 Merkle Root 与快照一致" ;;
            "AirdropDistributor.TOTAL_SHARE == fixture totalShare") label="空投总份额与快照一致" ;;
            "AirdropDistributor.airdropInfo.remainingAmount == token balance") label="空投剩余数量与合约余额一致" ;;
            "AirdropDistributor claim round reached by now") label="已到达空投铸造起始轮" ;;
            "AirdropDistributor.claimableAmount(unclaimed fixture entry)") label="未铸造快照账户的空投报价" ;;
            "ETH balance of "*) label="初始账户 ETH 余额" ;;
        esac
        printf '| %s | %s | %s | %s |\n' "$label" "$expected" "$actual" "$status"
    done
    echo ""
    echo "## 复现方法"
    echo ""
    echo '```bash'
    echo "make bootstrap$PINNED_ARG$PORT_ARG              # 在 $RPC_URL 启动全新的 Anvil 链"
    echo "make verify$PINNED_ARG$PORT_ARG                 # 重新运行以上检查"
    echo "cast code $PHASE --rpc-url $RPC_URL | cast keccak"
    echo "cast call $PHASE 'currentPhase()(uint256)' --rpc-url $RPC_URL"
    echo "cast call $MEMBER_NFT 'balanceOf(address)(uint256)' $first_seed --rpc-url $RPC_URL"
    echo "cast call $PAIR 'getReserves()(uint112,uint112,uint32)' --rpc-url $RPC_URL"
    echo '```'
    echo ""
    echo "以下示例展示如何为夹具账户铸造空投（尚未铸造的索引为 ${UNCLAIMED_INDEX}）。"
    echo "空投会发送给 \`msg.sender\`，因此请使用持有该份额的账户发送交易："
    echo ""
    echo '```bash'
    echo "cast call $DISTRIBUTOR 'claimableAmount(address,address,uint256,bytes32[])(uint256)' \\"
    echo "  $TOKEN $unclaimed_addr $unclaimed_share '$unclaimed_proof_args' --rpc-url $RPC_URL"
    echo "cast send $DISTRIBUTOR 'claim(address,uint256,bytes32[])' \\"
    echo "  $TOKEN $unclaimed_share '$unclaimed_proof_args' --rpc-url $RPC_URL --private-key <claimant key>"
    echo '```'
    echo ""
    echo "创世快照 URI 在部署时固定为：\`$GENESIS_AIRDROP_SNAPSHOT_URI\`。"
} >"$REPORT"

say ""
if [ "$FAILED" -eq 0 ]; then
    say "  全部检查通过 — 报告已写入 ${REPORT#"$ROOT"/}"
    exit 0
fi
say "  验证失败 — 请查看 ${REPORT#"$ROOT"/}"
exit 1
