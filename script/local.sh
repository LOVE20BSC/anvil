#!/usr/bin/env bash
# Local chain orchestrator for the anvil31337_dev profile.
#
# Every step is a subcommand so `make bootstrap` is just a sequence, and a failed step can be re-run
# on its own. Nothing here writes outside this repository: the sibling checkouts are read-only
# inputs (sources and ../dex/build artifacts) and no command in this file runs inside them.
#
#   preflight    tool + sibling + artifact checks, no chain interaction
#   fixture      (re)generate the selected chain's airdrop snapshot
#   anvil        start anvil with params/anvil31337_dev/network.params, or reuse a healthy one
#   check-owner PORT  verify a local test node's PID record without contacting it
#   stop         stop the anvil started by this repo (pid file in .anvil/, or .anvil/<port>/ for
#                a non-default port; 8545 stays in the historical flat layout)
#   fresh        assert deployer nonce 0 + no Multicall3 (bootstrap also requires block 0)
#   multicall3   deploy Multicall3 at its canonical address from the upstream pre-signed tx
#   libraries    deploy the selected Action source's linked libraries
#   deploy       deploy WETH + UniswapV2 + core (with its AirdropDistributor) + action + group-chat
#   seed         advance to the genesis claim round, then seed identities/liquidity/ETH
#   export       build the selected chain's deployment JSON and ABIs
#   verify       cast-level assertions over every exported address (writes its VERIFIED.md)
#   test         rebuild unlinked artifacts and check deployment scripts against the selected sources
#   bootstrap    preflight -> fixture -> build -> anvil -> fresh -> multicall3 -> libraries ->
#                deploy -> seed -> export -> verify -> interval mining
#
# Two source trees can be compiled, selected by PINNED (default 0):
#   PINNED=0  the live sibling checkouts, reached through the committed .siblings/ symlinks. Every
#             sibling edit is compiled immediately - the local-development default.
#   PINNED=1  the read-only git worktrees under .siblings-pinned/, created by `make pin` from the
#             commits in siblings.lock. Every remapping is rewritten to that tree through
#             FOUNDRY_REMAPPINGS and the dex creation bytecode is read from the pinned snapshot, so
#             a sibling that is mid-change cannot break the chain (see README "Pinned siblings").
#             Requires `make pin` first; preflight refuses with the exact command when it is missing.
#
# The address book is only reproducible when the deployment starts from CREATE nonce 0 on a chain
# at block 0. `bootstrap` therefore refuses to reuse a chain: a dirty chain silently produces a
# different address set (that is exactly how the old, non-reproducible book was created). It starts
# anvil in automine mode (one transaction == one block, so even block numbers are deterministic),
# verifies the whole stack, and only then enables the configured interval mining the frontend expects.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PROFILE="${PROFILE:-anvil31337_dev}"
PARAMS_DIR="$ROOT/params/$PROFILE"
# The canonical chain keeps the historical paths, including the pid file for nodes already running
# from an older checkout. Every other port puts its build, deployment and export in .anvil/<port>/.
DEFAULT_ANVIL_PORT=8545

# shellcheck source=script/lib/params.sh
source "$ROOT/script/lib/params.sh"

# ------------------------------------------------------------------------------------------------
# logging
# ------------------------------------------------------------------------------------------------
BLUE='\033[0;34m'; GREEN='\033[0;32m'; YELLOW='\033[0;33m'; RED='\033[0;31m'; NC='\033[0m'
step() { printf "${BLUE}==>${NC} %s\n" "$*"; }
ok()   { printf "${GREEN}  ok${NC} %s\n" "$*"; }
warn() { printf "${YELLOW}  warn${NC} %s\n" "$*"; }
die()  { printf "${RED}  error${NC} %s\n" "$*" >&2; exit 1; }

# ------------------------------------------------------------------------------------------------
# parameters
# ------------------------------------------------------------------------------------------------
select_sibling_sources() {
    # Which sibling tree this run compiles: the live checkouts (default) or the pinned worktrees.
    # Every consumer below derives its paths from SIBLINGS_PREFIX, so there is exactly one place
    # where the two modes differ.
    case "${PINNED:-0}" in
        0 | 1) PINNED="${PINNED:-0}" ;;
        *) die "PINNED must be 0 or 1 (got '${PINNED}')" ;;
    esac
    export PINNED
    SIBLINGS_PREFIX=".siblings"
    if [ "$PINNED" = "1" ]; then
        SIBLINGS_PREFIX=".siblings-pinned"
        # FOUNDRY_REMAPPINGS takes precedence over remappings.txt and is de-duplicated by context, so
        # handing it every remapping rewritten to the pinned tree makes the file's live entries dead.
        # (No .siblings/ path is referenced, so the live checkouts are not read at all.) The value is
        # ONE REMAPPING PER LINE: forge 1.8.1 parses this variable as newline-separated, while a
        # comma-joined value becomes a single bogus remapping (that is why -R/comma is not used here).
        export FOUNDRY_REMAPPINGS
        FOUNDRY_REMAPPINGS="$(sed 's#\.siblings/#.siblings-pinned/#g' "$ROOT/remappings.txt")"
        # The dex creation bytecode comes from the gitignored ../dex/build: the pinned copy is the
        # hard-link snapshot `make pin` took next to the pinned dex worktree.
        export DEX_ARTIFACT_ROOT="$SIBLINGS_PREFIX/dex/build"
    fi
    export SIBLINGS_PREFIX
}

load_params() {
    local files=(network accounts dex multicall3 airdrop core action group-chat seed)
    local f
    for f in "${files[@]}"; do
        params_load "$PARAMS_DIR/$f.params"
    done
    select_sibling_sources

    if ! [[ "$ANVIL_PORT" =~ ^[1-9][0-9]{0,4}$ ]] || [ "$ANVIL_PORT" -gt 65535 ]; then
        die "ANVIL_PORT must be between 1 and 65535 (got '${ANVIL_PORT}')"
    fi
    export RPC_URL="http://${ANVIL_HOST}:${ANVIL_PORT}"
    if [ "$ANVIL_PORT" = "$DEFAULT_ANVIL_PORT" ]; then
        ANVIL_DIR="$ROOT/.anvil"
        EXPORT_DIR="${EXPORT_DIR:-$ROOT/export}"
    else
        ANVIL_DIR="$ROOT/.anvil/$ANVIL_PORT"
        # The export directory can be overridden explicitly so a verification produced on a
        # non-default port can be published as the repository's default `export/` (README §5).
        EXPORT_DIR="${EXPORT_DIR:-$ANVIL_DIR/export}"
        AIRDROP_SNAPSHOT_FILE="${ANVIL_DIR#"$ROOT"/}/${PROFILE}.airdrop.json"
        export FOUNDRY_OUT="$ANVIL_DIR/out"
        export FOUNDRY_CACHE_PATH="$ANVIL_DIR/cache"
        export FOUNDRY_BROADCAST="$ANVIL_DIR/broadcast"
    fi
    DEPLOYMENTS_DIR="$EXPORT_DIR/deployments"
    ANVIL_PID_FILE="$ANVIL_DIR/anvil.pid"
    ANVIL_LOG="$ANVIL_DIR/anvil.log"
    export PROFILE EXPORT_DIR
    export REPO_ROOT="$ROOT"
    export ADDRESSES_JSON_FILE="$DEPLOYMENTS_DIR/${PROFILE}.addresses.json"
    export LIBRARIES_JSON_FILE="$EXPORT_DIR/libraries.json"
    export DEPLOYMENT_INPUTS_FILE="$ANVIL_DIR/${PROFILE}.deployment-inputs.json"
    SNAPSHOT_ABS="$ROOT/$AIRDROP_SNAPSHOT_FILE"
    MULTICALL3_TX_ABS="$ROOT/$MULTICALL3_SIGNED_TX_FILE"

    # The deploy account is derived from the mnemonic so the key is never a committed secret.
    DEPLOYER_PRIVATE_KEY="$(cast wallet private-key --mnemonic "$SEED_MNEMONIC" --mnemonic-index "$DEPLOY_ACCOUNT_INDEX")"
    DEPLOYER_ADDRESS="$(cast wallet address --private-key "$DEPLOYER_PRIVATE_KEY")"
    export DEPLOYER_PRIVATE_KEY DEPLOYER_ADDRESS

    mkdir -p "$DEPLOYMENTS_DIR" "$ANVIL_DIR"
}

require_tools() {
    local missing=()
    local tool
    for tool in forge cast anvil python3; do
        command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
    done
    if [ "${#missing[@]}" -ne 0 ]; then
        die "missing required tools: ${missing[*]} (foundry lives in ~/.foundry/bin; add it to PATH)"
    fi
}

# ------------------------------------------------------------------------------------------------
# preflight
# ------------------------------------------------------------------------------------------------
# The remappings point into .siblings/<repo>, committed relative symlinks. They are what keeps solc
# from compiling the same sibling file under two different source-unit names (see README
# "Remappings"); recreate them if a checkout lost them.
ensure_symlinks() {
    local repo target
    mkdir -p "$ROOT/.siblings"
    for repo in core action group-chat libs dex periphery tools; do
        target="../../$repo"
        if [ ! -e "$ROOT/.siblings/$repo" ]; then
            ln -sfn "$target" "$ROOT/.siblings/$repo"
            ok "created .siblings/$repo -> $target"
        fi
    done
}

# PINNED=1 builds from `.siblings-pinned/<repo>` worktrees registered by `make pin`. Nothing is
# created here on purpose: a pin is a deliberate, recorded decision (siblings.lock) and a missing or
# stale worktree must fail with the exact command instead of silently pinning HEAD.
ensure_pinned() {
    local repo sha dir head reachable lib
    [ -f "$ROOT/siblings.lock" ] || die "PINNED=1 needs siblings.lock - it records the pinned commits
    Restore it from git: git -C $ROOT checkout -- siblings.lock"
    for repo in core action group-chat libs dex periphery tools; do
        sha="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["repos"][sys.argv[2]]["sha"])' \
            "$ROOT/siblings.lock" "$repo" 2>/dev/null || true)"
        [ -n "$sha" ] || die "siblings.lock has no repos.$repo.sha
    Fix the file (see README 'Pinned siblings') or regenerate it after a green PINNED=0 bootstrap:
      make pin-lock"
        dir="$ROOT/.siblings-pinned/$repo"
        [ -d "$dir" ] || die "PINNED=1: pinned worktree missing: ${dir#"$ROOT"/} (siblings.lock wants $repo@${sha:0:7})
    Create the pinned tree once, then re-run:
      make pin"
        head="$(git -C "$dir" rev-parse --verify HEAD 2>/dev/null || true)"
        [ "$head" = "$sha" ] || die "PINNED=1: pinned worktree ${dir#"$ROOT"/} is at ${head:-<not a git worktree>}, siblings.lock wants ${sha:0:7}
    Refresh it, then re-run:
      make unpin && make pin"
    done
    local artifact
    for artifact in \
        core/UniswapV2Factory.sol/UniswapV2Factory.json \
        core/UniswapV2Pair.sol/UniswapV2Pair.json \
        periphery/UniswapV2Router02.sol/UniswapV2Router02.json; do
        [ -s "$ROOT/.siblings-pinned/dex/build/$artifact" ] \
            || die "PINNED=1: pinned dex artifact missing: .siblings-pinned/dex/build/$artifact
    The pinned dex worktree has no build output; the snapshot it is read from is taken by 'make pin'.
    Recreate it (needs the live build, see preflight):
      make -C ../dex build && make unpin && make pin"
    done
    reachable="$(sed -n 's#^[^=]*=\.siblings/\(.*\)lib/\([^/]*\)/.*#\1lib/\2#p' "$ROOT/remappings.txt")"
    while IFS= read -r lib; do
        [ -n "$lib" ] || continue
        repo="${lib%%/*}"
        dir="$ROOT/.siblings-pinned/$repo"
        sha="$(git -C "$dir" rev-parse "HEAD:${lib#*/}")"
        head=""
        if [ -e "$ROOT/.siblings-pinned/$lib/.git" ]; then
            head="$(git -C "$ROOT/.siblings-pinned/$lib" rev-parse --verify HEAD 2>/dev/null || true)"
        fi
        [ "$head" = "$sha" ] || die "PINNED=1: $lib is missing or at the wrong commit. Refresh with 'make pin'."
    done <<<"$reachable"
    reachable="$(printf '%s\n' "$reachable" | paste -sd' ' -)"
    ok "pinned siblings verified: 7 worktrees at siblings.lock (compiled submodules: ${reachable:-none})"
}

cmd_preflight() {
    load_params
    require_tools
    step "preflight (${PROFILE}, chain ${CHAIN_ID}, rpc ${RPC_URL}, PINNED=${PINNED})"
    ensure_symlinks
    if [ "$PINNED" = "1" ]; then
        ensure_pinned
    else
        ok "siblings: live checkouts via .siblings/ (PINNED=0)"
    fi

    local sibling
    for sibling in core action group-chat libs dex periphery tools; do
        [ -d "$ROOT/../$sibling" ] || die "missing sibling checkout: $ROOT/../$sibling (read-only input)"
    done
    ok "sibling checkouts present (core action group-chat libs dex periphery tools)"

    local artifact dex_build="../dex/build"
    [ "$PINNED" = "1" ] && dex_build=".siblings-pinned/dex/build"
    for artifact in \
        core/UniswapV2Factory.sol/UniswapV2Factory.json \
        core/UniswapV2Pair.sol/UniswapV2Pair.json \
        periphery/UniswapV2Router02.sol/UniswapV2Router02.json; do
        [ -s "$ROOT/$dex_build/$artifact" ] || die "missing dex artifact: $dex_build/$artifact
    Build it in a throwaway copy, or run this in the dex repo yourself:
      make -C ../dex build
    This repo never builds ../dex for you: `make build` there writes into ../dex.
    PINNED=1 additionally snapshots that build output with `make pin`."
    done
    ok "dex creation bytecode artifacts present in $dex_build (hash-asserted during deploy)"

    [ -s "$MULTICALL3_TX_ABS" ] || die "missing Multicall3 signed-tx fixture: $MULTICALL3_SIGNED_TX_FILE"
    local tx_sha
    tx_sha="$(tr -d '\n' <"$MULTICALL3_TX_ABS" | shasum -a 256 | cut -d' ' -f1)"
    [ "$tx_sha" = "$MULTICALL3_SIGNED_TX_SHA256" ] \
        || die "Multicall3 signed-tx fixture checksum mismatch: got $tx_sha want $MULTICALL3_SIGNED_TX_SHA256"
    ok "Multicall3 signed transaction matches its pinned sha256"

    local canonical
    canonical="$(cast compute-address "$MULTICALL3_DEPLOYER_ADDRESS" --nonce "$MULTICALL3_DEPLOYER_NONCE")"
    [ "$(printf '%s' "$canonical" | tr '[:upper:]' '[:lower:]')" = "$(printf '%s' "$MULTICALL3_ADDRESS" | tr '[:upper:]' '[:lower:]')" ] \
        || die "CREATE(deployer,nonce) is $canonical, expected the canonical Multicall3 address $MULTICALL3_ADDRESS"
    ok "Multicall3 deployer/nonce produce the canonical address $MULTICALL3_ADDRESS"
}

# ------------------------------------------------------------------------------------------------
# fixture
# ------------------------------------------------------------------------------------------------
cmd_fixture() {
    load_params
    step "airdrop snapshot"
    python3 "$ROOT/script/gen_airdrop_fixture.py" \
        --mnemonic "$SEED_MNEMONIC" \
        --start-index "$SEED_ACCOUNT_START_INDEX" \
        --count "$SEED_ACCOUNT_COUNT" \
        --total-share "$TOTAL_SHARE" \
        --source-chain-id "$SOURCE_CHAIN_ID" \
        --source-block-number "$SOURCE_BLOCK_NUMBER" \
        --source-burn-address "$SOURCE_BURN_ADDRESS" \
        --output "$SNAPSHOT_ABS"
}

# ------------------------------------------------------------------------------------------------
# anvil
# ------------------------------------------------------------------------------------------------
rpc_chain_id() {
    cast chain-id --rpc-url "$RPC_URL" 2>/dev/null || true
}

process_start_identity() {
    local pid="$1" started
    started="$(LC_ALL=C ps -p "$pid" -o lstart= 2>/dev/null | awk '{$1=$1}1' || true)"
    [ -n "$started" ] || return 1
    printf '%s\n' "$started" | shasum -a 256 | awk '{print $1}'
}

process_state() {
    local pid="$1"
    ps -p "$pid" -o stat= 2>/dev/null | awk '{$1=$1}1' || true
}

process_is_running() {
    local state
    state="$(process_state "$1")"
    if [ -n "$state" ]; then
        [[ "$state" != Z* && "$state" != X* ]]
    else
        kill -0 "$1" 2>/dev/null
    fi
}

process_has_exited() {
    local pid="$1" state
    state="$(process_state "$pid")"
    if [[ "$state" == Z* || "$state" == X* ]]; then
        return 0
    fi
    [ -z "$state" ] && ! kill -0 "$pid" 2>/dev/null
}

valid_process_identity() {
    [[ "$1" =~ ^[0-9a-f]{64}$ ]]
}

process_matches_anvil_endpoint() {
    local pid="$1" comm command
    local -a words
    local i chain_id_count=0 host_count=0 port_count=0

    comm="$(ps -p "$pid" -o comm= 2>/dev/null | awk '{$1=$1}1' || true)"
    comm="${comm##*/}"
    [ "$comm" = "anvil" ] || return 1

    command="$(ps -p "$pid" -o command= 2>/dev/null || true)"
    [ -n "$command" ] || return 1
    IFS=$' \t\n' read -r -a words <<<"$command"
    [ "${#words[@]}" -gt 0 ] || return 1

    for ((i = 1; i < ${#words[@]}; i++)); do
        case "${words[i]}" in
            --chain-id)
                [ $((i + 1)) -lt "${#words[@]}" ] \
                    && [ "${words[$((i + 1))]}" = "$CHAIN_ID" ] || return 1
                chain_id_count=$((chain_id_count + 1))
                i=$((i + 1))
                ;;
            --host)
                [ $((i + 1)) -lt "${#words[@]}" ] \
                    && [ "${words[$((i + 1))]}" = "$ANVIL_HOST" ] || return 1
                host_count=$((host_count + 1))
                i=$((i + 1))
                ;;
            --port)
                [ $((i + 1)) -lt "${#words[@]}" ] \
                    && [ "${words[$((i + 1))]}" = "$ANVIL_PORT" ] || return 1
                port_count=$((port_count + 1))
                i=$((i + 1))
                ;;
        esac
    done

    [ "$chain_id_count" -eq 1 ] && [ "$host_count" -eq 1 ] && [ "$port_count" -eq 1 ]
}

pid_matches_recorded_anvil() {
    local pid="$1" rec_host="$2" rec_port="$3" recorded_identity="$4" current_identity

    [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
    valid_process_identity "$recorded_identity" || return 1
    [ "$rec_host" = "$ANVIL_HOST" ] && [ "$rec_port" = "$ANVIL_PORT" ] || return 1
    process_is_running "$pid" || return 1

    current_identity="$(process_start_identity "$pid")" || return 1
    [ "$current_identity" = "$recorded_identity" ] || return 1
    process_matches_anvil_endpoint "$pid"
}

# Reuse stop's ownership check for test controls. Avoid load_params here: even a status
# query must neither create directories nor derive a deployment key.
cmd_check_owner() {
    local ANVIL_PORT="${1:-}" ANVIL_HOST=127.0.0.1 CHAIN_ID=31337
    if ! [[ "$ANVIL_PORT" =~ ^[1-9][0-9]{0,4}$ ]] || [ "$ANVIL_PORT" -gt 65535 ] \
        || [ "$ANVIL_PORT" = "$DEFAULT_ANVIL_PORT" ]; then
        die "select an explicit local test port other than $DEFAULT_ANVIL_PORT"
    fi
    local record=".anvil/$ANVIL_PORT/anvil.pid" pid host port identity extra
    if [ ! -f "$record" ] || ! read -r pid host port identity extra <"$record" \
        || [ -n "$extra" ] || ! pid_matches_recorded_anvil "$pid" "$host" "$port" "$identity"; then
        die "cannot verify this repo's Anvil on 127.0.0.1:$ANVIL_PORT using $record"
    fi
}

remove_pid_record_if_matches() {
    local pid="$1" rec_host="$2" rec_port="$3" recorded_identity="$4"
    local current_pid current_host current_port current_identity extra

    [ -f "$ANVIL_PID_FILE" ] || return 0
    read -r current_pid current_host current_port current_identity extra <"$ANVIL_PID_FILE" \
        || return 0
    if [ -z "$extra" ] \
        && [ "$current_pid" = "$pid" ] \
        && [ "$current_host" = "$rec_host" ] \
        && [ "$current_port" = "$rec_port" ] \
        && [ "$current_identity" = "$recorded_identity" ]; then
        rm -f "$ANVIL_PID_FILE"
    fi
    return 0
}

terminate_pid_bounded() {
    local pid="$1" recorded_identity="${2:-}" current_identity i

    if ! kill -TERM "$pid" 2>/dev/null; then
        process_has_exited "$pid" && return 0
        return 2
    fi

    # Send SIGTERM once. Polling checks the recorded identity again so a recycled PID is never
    # signalled a second time. A zombie has finished executing even if its parent has not reaped it.
    for i in {1..50}; do
        if process_has_exited "$pid"; then
            return 0
        fi
        if [ -n "$recorded_identity" ]; then
            current_identity="$(process_start_identity "$pid" || true)"
            if [ -n "$current_identity" ] && [ "$current_identity" != "$recorded_identity" ]; then
                return 0
            fi
        fi
        sleep 0.1
    done
    return 1
}

# The bootstrap deploys in automine mode (one transaction == one block), which makes the exported
# block numbers deterministic as well as the addresses. The frontend and the phase clock need the
# profile's configured interval mining, so it is switched on only AFTER export/verify. `make anvil` (the
# standalone developer chain) starts with it enabled immediately.
enable_interval_mining() {
    if [ "${ANVIL_BLOCK_TIME:-0}" -gt 0 ] 2>/dev/null; then
        cast rpc anvil_setIntervalMining "$ANVIL_BLOCK_TIME" --rpc-url "$RPC_URL" >/dev/null
        ok "interval mining enabled (${ANVIL_BLOCK_TIME}s per block)"
    fi
}

# Suffix for the copy-paste recovery commands: empty on the default port, ` PORT=<port>` otherwise.
# It keeps the hints correct for an automated chain on 8555 instead of telling the operator to stop
# the developer's 8545 chain by mistake.
port_arg() {
    if [ "$ANVIL_PORT" = "$DEFAULT_ANVIL_PORT" ]; then
        printf ''
    else
        printf ' PORT=%s' "$ANVIL_PORT"
    fi
}

cmd_anvil() {
    load_params
    require_tools
    step "anvil ${ANVIL_HOST}:${ANVIL_PORT} (chain ${CHAIN_ID})"

    # Inspect an existing ownership record before probing the endpoint or touching its log. A live
    # record that cannot be proven to belong to the exact recorded process is evidence that another
    # launch would overwrite. Only a complete record whose process is definitely gone is stale.
    local pid="" rec_host="" rec_port="" recorded_identity="" extra=""
    local prior_owned=0 prior_state
    if [ -f "$ANVIL_PID_FILE" ]; then
        if ! read -r pid rec_host rec_port recorded_identity extra <"$ANVIL_PID_FILE" \
            || [[ ! "$pid" =~ ^[1-9][0-9]*$ ]] || [ -z "$rec_host" ] || [ -z "$rec_port" ]; then
            die "malformed ${ANVIL_PID_FILE#"$ROOT"/}; refusing to launch or truncate ${ANVIL_LOG#"$ROOT"/}"
        fi
        if [ -n "$extra" ]; then
            die "malformed ${ANVIL_PID_FILE#"$ROOT"/}; refusing to launch or truncate ${ANVIL_LOG#"$ROOT"/}"
        fi

        prior_state="$(process_state "$pid")"
        if [ -n "$prior_state" ] && [[ "$prior_state" != Z* && "$prior_state" != X* ]]; then
            if [ "$rec_host" != "$ANVIL_HOST" ] || [ "$rec_port" != "$ANVIL_PORT" ]; then
                die "live pid $pid records ${rec_host}:${rec_port}, not ${ANVIL_HOST}:${ANVIL_PORT}; refusing to start a second anvil"
            fi
            if [ -z "$recorded_identity" ]; then
                die "live pid $pid has a legacy three-field record with no startup identity; refusing to start a second anvil"
            fi
            if ! valid_process_identity "$recorded_identity" \
                || ! pid_matches_recorded_anvil "$pid" "$rec_host" "$rec_port" "$recorded_identity"; then
                die "live pid $pid is recorded for ${RPC_URL}, but its process identity or exact endpoint cannot be proven; refusing to start a second anvil"
            fi
            prior_owned=1
        elif process_has_exited "$pid" \
            && [ -n "$recorded_identity" ] && valid_process_identity "$recorded_identity" \
            && [ -z "$extra" ] && [ "$rec_host" = "$ANVIL_HOST" ] && [ "$rec_port" = "$ANVIL_PORT" ]; then
            rm -f "$ANVIL_PID_FILE"
            ok "removed stale pid record for exited pid $pid"
        else
            die "pid $pid is not running, but ${ANVIL_PID_FILE#"$ROOT"/} cannot be proven stale; refusing to launch or truncate ${ANVIL_LOG#"$ROOT"/}"
        fi
    fi

    local running_id
    running_id="$(rpc_chain_id)"
    if [ "$prior_owned" = "1" ]; then
        if [ "${BOOTSTRAP_ACTIVE:-0}" = "1" ]; then
            die "bootstrap refuses to reuse the live pid $pid recorded for ${RPC_URL}.
    Stop it and remove all chain/build state first:
      make stop$(port_arg) && make clean$(port_arg) && make bootstrap$(port_arg)"
        fi
        if [ "$running_id" = "$CHAIN_ID" ]; then
            ok "chain started by this repo is still running (pid $pid) - reusing it"
            return 0
        fi
        die "pid $pid is still recorded for ${RPC_URL}, but the endpoint answered '${running_id:-no chain id}'; refusing to launch a second anvil while the saved process may still be starting"
    fi
    if [ "${BOOTSTRAP_ACTIVE:-0}" = "1" ] && [ "$running_id" = "$CHAIN_ID" ]; then
        # bootstrap must own a FRESH chain. Reusing a chain that has already served a deployment
        # moves the deployer to a later nonce and silently changes every CREATE address - the exact
        # failure that produced the unreproducible address book this guard exists to prevent.
        die "a chain is already running at ${RPC_URL}; bootstrap only deploys onto a fresh chain.
    Stop it and remove all chain/build state first:
      make stop$(port_arg) && make clean$(port_arg) && make bootstrap$(port_arg)"
    fi
    if [ "$running_id" = "$CHAIN_ID" ]; then
        # Only a chain THIS repo started may be reused. Anything else on the same port belongs to
        # another project (a very common case on a developer machine), and deploying the whole stack
        # onto it would silently pollute it and produce an address book nobody can reproduce.
        # `make anvil` may reuse its own chain; `make bootstrap` deliberately does not (see above).
        die "something is already serving chain ${CHAIN_ID} at ${RPC_URL}, but it was not started by this repo (no live ${ANVIL_PID_FILE#"$ROOT"/}).
    Refusing to deploy onto an unknown chain. Either stop that process yourself, or pick another port:
      make bootstrap PORT=<free port>"
    fi
    if [ -n "$running_id" ]; then
        die "${RPC_URL} answers with a different chain id (${running_id}); stop it or run with PORT=<free port>"
    fi

    : >"$ANVIL_LOG"
    # No --block-time: automine, one block per transaction. This keeps the export deterministic
    # (block numbers included); interval mining is enabled after bootstrap / immediately for
    # `make anvil`.
    nohup anvil \
        --chain-id "$CHAIN_ID" \
        --host "$ANVIL_HOST" \
        --port "$ANVIL_PORT" \
        --accounts "$ANVIL_ACCOUNTS" \
        --balance "$ANVIL_BALANCE" \
        --gas-limit "$ANVIL_GAS_LIMIT" \
        --code-size-limit "$ANVIL_CODE_SIZE_LIMIT" \
        --base-fee "$ANVIL_BASE_FEE" \
        >>"$ANVIL_LOG" 2>&1 &
    local anvil_pid="$!" anvil_identity
    if ! anvil_identity="$(process_start_identity "$anvil_pid")"; then
        local identity_termination_status=0
        terminate_pid_bounded "$anvil_pid" || identity_termination_status=$?
        if [ "$identity_termination_status" = "0" ]; then
            die "anvil started but its process identity could not be recorded; the launched pid was stopped"
        fi

        # The PID came from `$!`, so this process is the child launched above even though its start
        # identity was unavailable. Retain the PID and endpoint as evidence for manual recovery.
        if [ ! -e "$ANVIL_PID_FILE" ]; then
            printf '%s %s %s\n' "$anvil_pid" "$ANVIL_HOST" "$ANVIL_PORT" >"$ANVIL_PID_FILE"
        fi
        if [ "$identity_termination_status" = "2" ]; then
            die "anvil started but its process identity could not be recorded and pid $anvil_pid could not be signalled; the unverified PID record and log ${ANVIL_LOG#"$ROOT"/} are retained as evidence. Inspect both, terminate pid $anvil_pid yourself, then remove ${ANVIL_PID_FILE#"$ROOT"/} before retrying"
        fi
        die "anvil started but its process identity could not be recorded and pid $anvil_pid remained live after SIGTERM; the unverified PID record and log ${ANVIL_LOG#"$ROOT"/} are retained as evidence. Inspect both, terminate pid $anvil_pid yourself, then remove ${ANVIL_PID_FILE#"$ROOT"/} before retrying"
    fi
    # Keep the first three fields stable for existing readers. The fourth field hashes the portable
    # process start identity, so a recycled PID cannot inherit this repository's ownership.
    printf '%s %s %s %s\n' "$anvil_pid" "$ANVIL_HOST" "$ANVIL_PORT" "$anvil_identity" >"$ANVIL_PID_FILE"

    local i
    for i in $(seq 1 50); do
        if [ "$(rpc_chain_id)" = "$CHAIN_ID" ]; then
            if ! pid_matches_recorded_anvil "$anvil_pid" "$ANVIL_HOST" "$ANVIL_PORT" "$anvil_identity"; then
                die "$RPC_URL answers with chain $CHAIN_ID, but the pid launched by this repo no longer matches its recorded identity and exact endpoint; leaving ${ANVIL_PID_FILE#"$ROOT"/} for recovery"
            fi
            ok "anvil up (pid $anvil_pid, automine, log ${ANVIL_LOG#"$ROOT"/})"
            if [ "${BOOTSTRAP_ACTIVE:-0}" != "1" ]; then
                enable_interval_mining
            fi
            return 0
        fi
        sleep 0.2
    done
    if pid_matches_recorded_anvil "$anvil_pid" "$ANVIL_HOST" "$ANVIL_PORT" "$anvil_identity"; then
        local termination_status=0
        terminate_pid_bounded "$anvil_pid" "$anvil_identity" || termination_status=$?
        if [ "$termination_status" = "0" ]; then
            remove_pid_record_if_matches \
                "$anvil_pid" "$ANVIL_HOST" "$ANVIL_PORT" "$anvil_identity"
            die "anvil did not become ready on $RPC_URL; stopped the verified startup pid $anvil_pid - see ${ANVIL_LOG#"$ROOT"/}"
        fi
        if [ "$termination_status" = "2" ]; then
            die "anvil did not become ready on $RPC_URL and verified pid $anvil_pid could not be signalled; the PID record and log ${ANVIL_LOG#"$ROOT"/} are retained for recovery - inspect both before running make stop$(port_arg)"
        fi
        die "anvil did not become ready on $RPC_URL and verified pid $anvil_pid remained live after SIGTERM; the PID record and log ${ANVIL_LOG#"$ROOT"/} are retained for recovery - inspect both before running make stop$(port_arg)"
    fi
    if ! process_is_running "$anvil_pid"; then
        remove_pid_record_if_matches \
            "$anvil_pid" "$ANVIL_HOST" "$ANVIL_PORT" "$anvil_identity"
        die "anvil exited before becoming ready on $RPC_URL - see ${ANVIL_LOG#"$ROOT"/}"
    fi
    die "anvil did not become ready on $RPC_URL and its live pid no longer matches the recorded identity; leaving ${ANVIL_PID_FILE#"$ROOT"/} for recovery - see ${ANVIL_LOG#"$ROOT"/}"
}

cmd_stop() {
    load_params
    step "stop anvil (chain ${CHAIN_ID} on ${RPC_URL})"
    if [ -f "$ANVIL_PID_FILE" ]; then
        local pid rec_host rec_port recorded_identity extra
        if ! read -r pid rec_host rec_port recorded_identity extra <"$ANVIL_PID_FILE" \
            || [[ ! "$pid" =~ ^[1-9][0-9]*$ ]] || [ -z "$rec_host" ] || [ -z "$rec_port" ] \
            || [ -n "$extra" ]; then
            warn "malformed ${ANVIL_PID_FILE#"$ROOT"/}; leaving it in place"
            return 1
        fi
        local pid_state
        pid_state="$(process_state "$pid")"
        if process_has_exited "$pid"; then
            rm -f "$ANVIL_PID_FILE"
            warn "pid $pid has exited; removed its pid file"
            return 0
        fi
        if [ "$rec_host" != "$ANVIL_HOST" ] || [ "$rec_port" != "$ANVIL_PORT" ]; then
            warn "pid $pid is live but records ${rec_host}:${rec_port}, not ${ANVIL_HOST}:${ANVIL_PORT}; leaving it and the pid file alone"
            return 1
        fi
        if [ -z "$recorded_identity" ]; then
            warn "pid $pid is live but its legacy three-field record has no startup identity; ownership cannot be proven, so the pid file is left in place"
            return 1
        fi
        if ! pid_matches_recorded_anvil "$pid" "$rec_host" "$rec_port" "$recorded_identity"; then
            warn "pid $pid is live but its process identity or exact endpoint does not match this repo's record; leaving it and the pid file alone"
            return 1
        fi
        local termination_status=0
        terminate_pid_bounded "$pid" "$recorded_identity" || termination_status=$?
        if [ "$termination_status" = "0" ]; then
            rm -f "$ANVIL_PID_FILE"
            ok "stopped pid $pid"
            return 0
        fi
        if [ "$termination_status" = "2" ]; then
            warn "failed to stop pid $pid; leaving the pid file for recovery"
            return 1
        fi
        warn "pid $pid did not exit within 5 seconds; leaving the pid file for recovery"
        return 1
    else
        warn "no ${ANVIL_PID_FILE#"$ROOT"/} - was the chain started by this repo?"
    fi
}

# ------------------------------------------------------------------------------------------------
# fresh-chain guard
# ------------------------------------------------------------------------------------------------
# Addresses are CREATE(deployer, nonce) results. A chain that has already processed a transaction is
# not reproducible, even if it has the same chain id. This asserts the facts that make the export
# deterministic from nonce 0: the deployer has sent nothing and the canonical Multicall3 address is
# still empty (it is published by a different account, so a non-zero deployer nonce would not catch a
# half-published chain). During bootstrap it additionally requires block 0: the deployment runs in
# automine mode, and that is what makes the exported block numbers identical between clean runs.
# A standalone `make anvil` ticks blocks while it sits idle, so only bootstrap pins the height.
cmd_fresh() {
    load_params
    step "fresh-chain guard"
    local block nonce multicall_code used=0
    block="$(cast block-number --rpc-url "$RPC_URL")"
    nonce="$(cast nonce "$DEPLOYER_ADDRESS" --rpc-url "$RPC_URL")"
    multicall_code="$(cast code "$MULTICALL3_ADDRESS" --rpc-url "$RPC_URL")"
    [ "$nonce" = "0" ] || used=1
    [ "$multicall_code" = "0x" ] || used=1
    if [ "${BOOTSTRAP_ACTIVE:-0}" = "1" ] && [ "$block" != "0" ]; then
        used=1
    fi
    if [ "$used" = "1" ]; then
        die "refusing to deploy onto a used chain: block=$block, deployer nonce=$nonce, Multicall3 code=${#multicall_code} hex chars.
    A non-fresh chain changes every CREATE address and produces an address book that nobody can
    reproduce. Reset the chain and every build artifact first:
      make stop$(port_arg) && make clean$(port_arg) && make bootstrap$(port_arg)"
    fi
    ok "fresh enough (${DEPLOYER_ADDRESS} nonce 0, Multicall3 absent, block $block)"
}

# ------------------------------------------------------------------------------------------------
# multicall3 (canonical address, upstream pre-signed transaction)
# ------------------------------------------------------------------------------------------------
cmd_multicall3() {
    load_params
    step "Multicall3 at ${MULTICALL3_ADDRESS}"

    local code
    code="$(cast code "$MULTICALL3_ADDRESS" --rpc-url "$RPC_URL")"
    if [ "$code" != "0x" ]; then
        ok "already deployed ($(( (${#code} - 2) / 2 )) bytes) - skipping"
        return 0
    fi

    # anvil-only cheat: the upstream deployer EOA starts empty on a fresh chain.
    cast rpc anvil_setBalance "$MULTICALL3_DEPLOYER_ADDRESS" \
        "$(cast to-hex "$MULTICALL3_DEPLOYER_FUNDING")" --rpc-url "$RPC_URL" >/dev/null
    ok "funded deployer ${MULTICALL3_DEPLOYER_ADDRESS} with ${MULTICALL3_DEPLOYER_FUNDING} wei"

    local tx blk_before blk_after
    tx="$(tr -d '\n' <"$MULTICALL3_TX_ABS")"
    blk_before="$(cast block-number --rpc-url "$RPC_URL")"
    cast publish "$tx" --rpc-url "$RPC_URL" >/dev/null
    ok "published upstream signed transaction (CREATE from ${MULTICALL3_DEPLOYER_ADDRESS}, nonce ${MULTICALL3_DEPLOYER_NONCE})"

    code="$(cast code "$MULTICALL3_ADDRESS" --rpc-url "$RPC_URL")"
    [ "$code" != "0x" ] || die "no code at $MULTICALL3_ADDRESS after publishing the transaction"
    # Functional check: Multicall3.getBlockNumber() must answer. This proves the runtime code is the
    # real Multicall3 and not an unrelated contract that happened to be created there.
    local block
    block="$(cast call "$MULTICALL3_ADDRESS" "getBlockNumber()(uint256)" --rpc-url "$RPC_URL")"
    [ "$block" -gt 0 ] || die "Multicall3.getBlockNumber() returned $block"
    ok "code present ($(( (${#code} - 2) / 2 )) bytes), getBlockNumber() = $block"

    # Multicall3 is published outside the forge broadcast, so its block number is recorded here for
    # script/export.py (which otherwise only sees DeployLocal's transactions). The block is found by
    # asking for the code AT a block: anvil keeps historical state, and the first block that reports
    # code is exactly the creation block. (`cast publish` prints the block hash, not the tx hash, so
    # parsing its output would be a trap.)
    blk_after="$(cast block-number --rpc-url "$RPC_URL")"
    local mc_block="" b
    for b in $(seq "$blk_before" $((blk_after + 2))); do
        if [ "$(cast code "$MULTICALL3_ADDRESS" --block "$b" --rpc-url "$RPC_URL")" != "0x" ]; then
            mc_block="$b"
            break
        fi
    done
    [ -n "$mc_block" ] || mc_block="$blk_after"
    printf '{"address": "%s", "blockNumber": %s}\n' "$MULTICALL3_ADDRESS" "$mc_block" \
        >"$DEPLOYMENTS_DIR/${PROFILE}.multicall3.json"
    ok "recorded deployment block ${mc_block}"
}

# ------------------------------------------------------------------------------------------------
# linked libraries
# ------------------------------------------------------------------------------------------------
library_targets() {
    # A previous deploy can leave linked artifacts in out/. Compile without addresses to recover
    # the link references for the selected source tree before reading them.
    env -u FOUNDRY_LIBRARIES forge build script/DeployLocal.s.sol >&2 || return
    python3 - "$SIBLINGS_PREFIX" <<'PYTHON'
import json
import os
import sys
from pathlib import Path

out = Path(os.environ.get("FOUNDRY_OUT", "out"))
action_source = f"{sys.argv[1]}/action/"
targets = {}
for executor in ("GroupJoin", "GroupActionExecutor", "GroupServiceExecutor"):
    artifact = out / f"{executor}.sol" / f"{executor}.json"
    references = json.loads(artifact.read_text())["bytecode"]["linkReferences"]
    for source, contracts in sorted(references.items()):
        if not source.startswith(action_source):
            raise SystemExit(f"{executor} links {source}, outside the selected source tree {action_source}")
        for name in sorted(contracts):
            if targets.setdefault(name, source) != source:
                raise SystemExit(f"multiple source units define linked library {name}")
if not targets:
    raise SystemExit("action artifacts contain no unlinked libraries")
print(",".join(f"{source}:{name}" for name, source in targets.items()))
PYTHON
}

link_args() {
    python3 - "$1" "$LIBRARIES_JSON_FILE" "$CHAIN_ID" <<'PYTHON'
import json
import sys
from pathlib import Path

targets = sys.argv[1].split(",")
addresses = json.loads(Path(sys.argv[2]).read_text())
expected_names = {target.rsplit(":", 1)[1] for target in targets}
if addresses.pop("chainId", None) != int(sys.argv[3]) or addresses.keys() != expected_names:
    raise SystemExit(f"{sys.argv[2]} does not match the selected source and chain. Run 'make libraries' for this port first.")
print(",".join(f"{target}:{addresses[target.rsplit(':', 1)[1]]}" for target in targets))
PYTHON
}

cmd_libraries() {
    load_params
    step "action linked libraries"
    local targets libs name addr
    local sources="$ANVIL_DIR/${PROFILE}.library-sources.json"
    rm -f "$sources" "$DEPLOYMENT_INPUTS_FILE"
    python3 "$ROOT/script/export.py" --capture-sources >"$sources.tmp"
    targets="$(library_targets)"
    ACTION_LINK_TARGETS="$targets" env -u FOUNDRY_LIBRARIES forge script script/DeployLibraries.s.sol:DeployLibraries \
        --sig "runLibraries()" \
        --rpc-url "$RPC_URL" \
        --private-key "$DEPLOYER_PRIVATE_KEY" \
        --broadcast --legacy --slow \
        >"$ANVIL_DIR/deploy-libraries.log" 2>&1 \
        || { tail -40 "$ANVIL_DIR/deploy-libraries.log" >&2; die "library deployment failed (see ${ANVIL_DIR#"$ROOT"/}/deploy-libraries.log)"; }

    libs="$(link_args "$targets")"
    while IFS=: read -r _ name addr; do
        cast code "$addr" --rpc-url "$RPC_URL" | grep -qv '^0x$' || die "no code at library $name ($addr)"
        ok "$name $addr"
    done <<< "${libs//,/$'\n'}"
    mv "$sources.tmp" "$sources"
}

# ------------------------------------------------------------------------------------------------
# deploy
# ------------------------------------------------------------------------------------------------
cmd_deploy() {
    load_params
    step "deploy (WETH -> UniswapV2 -> core [Phase, AirdropDistributor, Launch, ...] -> action -> group-chat -> periphery/tools)"
    [ -s "$LIBRARIES_JSON_FILE" ] || die "missing $LIBRARIES_JSON_FILE - run 'make libraries' first"
    [ -s "$SNAPSHOT_ABS" ] || die "missing $AIRDROP_SNAPSHOT_FILE - run 'make fixture' first"

    local sources="$ANVIL_DIR/${PROFILE}.library-sources.json"
    [ -s "$sources" ] || die "missing library source record - run 'make libraries' first"
    local current_sources
    current_sources="$(python3 "$ROOT/script/export.py" --capture-sources)"
    [ "$current_sources" = "$(cat "$sources")" ] \
        || die "sources changed since libraries were deployed - bootstrap again on a fresh chain"

    local targets libs
    targets="$(library_targets)"
    libs="$(link_args "$targets")"
    local -x AIRDROP_SNAPSHOT_SHA256
    AIRDROP_SNAPSHOT_SHA256="0x$(shasum -a 256 <"$SNAPSHOT_ABS" | cut -d' ' -f1)"
    # NOTE: the addresses are passed through FOUNDRY_LIBRARIES, not `--libraries`. In forge 1.8.1 the
    # CLI flag splits its whole value on ':' and therefore accepts exactly ONE library per invocation
    # ("failed to parse, too many arguments passed" otherwise), while the config env var accepts the
    # comma-separated list. Same parser, same result, working syntax.
    FOUNDRY_LIBRARIES="$libs" forge script script/DeployLocal.s.sol:DeployLocal \
        --sig "runLocal()" \
        --rpc-url "$RPC_URL" \
        --private-key "$DEPLOYER_PRIVATE_KEY" \
        --broadcast --legacy --slow \
        >"$ANVIL_DIR/deploy.log" 2>&1 \
        || { grep -v '^\s*$' "$ANVIL_DIR/deploy.log" | tail -40 >&2; die "deployment failed (see ${ANVIL_DIR#"$ROOT"/}/deploy.log)"; }
    python3 "$ROOT/script/export.py" --record-deployment "$CHAIN_ID" <"$sources"
    grep -E "^(WETH|UniswapV2|Airdrop|Phase|Launch|MemberNFT|Stake|Submit|Vote|Mint|LpExecutor|Group|Token|BatchTransfer|LOVE20Hub)" \
        "$ANVIL_DIR/deploy.log" | sed 's/^/  /' || true
    ok "deployed; address book written to $ADDRESSES_JSON_FILE"
}

# ------------------------------------------------------------------------------------------------
# seed
# ------------------------------------------------------------------------------------------------
# AirdropDistributor records the absolute claimableFromRound configured in core.params. The
# seed may start before the configured claim round. In that case every claim would
# revert ClaimRoundNotReached until phase 2. Mining the gap is chain control, not state forgery:
# it is the local equivalent of waiting for the round. It happens AFTER the DeployLocal broadcast,
# so the exported addresses/block numbers (read from that broadcast) are unchanged.
advance_to_claim_round() {
    local distributor token phase_addr claimable phase origin_blocks origin_phase_blocks
    local target_block current_block delta
    distributor="$(python3 -c "import json;print(json.load(open('$ADDRESSES_JSON_FILE'))['AIRDROP_DISTRIBUTOR_ADDRESS'])")"
    token="$(python3 -c "import json;print(json.load(open('$ADDRESSES_JSON_FILE'))['LOVE20_TOKEN_ADDRESS'])")"
    phase_addr="$(python3 -c "import json;print(json.load(open('$ADDRESSES_JSON_FILE'))['PHASE_ADDRESS'])")"

    # core@4200d35 exposes airdropInfo(token) instead of claimableFromRoundByTokenAddress; --json
    # keeps the tuple parseable (claimableFromRound is field index 2).
    claimable="$(cast call "$distributor" \
        'airdropInfo(address)((address,bytes32,uint256,uint256,uint256,uint256,uint256,string))' \
        "$token" --rpc-url "$RPC_URL" --json \
        | python3 -c 'import json,sys;print(json.load(sys.stdin)[0][2])' 2>/dev/null || true)"
    [ -n "$claimable" ] && [ "$claimable" != "0" ] \
        || die "AirdropDistributor has no genesis claim round - did the core deployment configure it?"
    phase="$(cast call "$phase_addr" 'currentPhase()(uint256)' --rpc-url "$RPC_URL" | awk '{print $1}')"
    if [ "$phase" -ge "$claimable" ]; then
        ok "already at claim round (phase $phase >= $claimable)"
        return 0
    fi

    origin_blocks="$(cast call "$phase_addr" 'ORIGIN_BLOCKS()(uint256)' --rpc-url "$RPC_URL" | awk '{print $1}')"
    origin_phase_blocks="$(cast call "$phase_addr" 'ORIGIN_PHASE_BLOCKS()(uint256)' --rpc-url "$RPC_URL" | awk '{print $1}')"
    target_block=$((origin_blocks + (claimable - 1) * origin_phase_blocks))
    current_block="$(cast block-number --rpc-url "$RPC_URL")"
    delta=$((target_block - current_block))
    [ "$delta" -gt 0 ] || die "cannot reach claim round $claimable from block $current_block"
    cast rpc anvil_mine "$(cast to-hex "$delta")" --rpc-url "$RPC_URL" >/dev/null
    phase="$(cast call "$phase_addr" 'currentPhase()(uint256)' --rpc-url "$RPC_URL" | awk '{print $1}')"
    [ "$phase" -ge "$claimable" ] || die "mined $delta blocks but phase is $phase < $claimable"
    ok "mined $delta blocks to reach claim round ($phase >= $claimable)"
}

cmd_seed() {
    load_params
    step "seed (advance to claim round, airdrop claims, MemberNFTs, liquidity, ETH balances)"
    local -x AIRDROP_SNAPSHOT_SHA256
    AIRDROP_SNAPSHOT_SHA256="$(python3 "$ROOT/script/export.py" --check-seed-snapshot "$CHAIN_ID")"
    advance_to_claim_round
    forge script script/SeedFlow.s.sol:SeedFlow \
        --sig "runSeed()" \
        --rpc-url "$RPC_URL" \
        --private-key "$DEPLOYER_PRIVATE_KEY" \
        --broadcast --legacy --slow \
        >"$ANVIL_DIR/seed.log" 2>&1 \
        || { grep -v '^\s*$' "$ANVIL_DIR/seed.log" | tail -40 >&2; die "seeding failed (see ${ANVIL_DIR#"$ROOT"/}/seed.log)"; }
    python3 "$ROOT/script/export.py" --record-seed "$CHAIN_ID"
    grep -E "^  (member|liquidity|airdrop|eth|pair|total)" "$ANVIL_DIR/seed.log" | sed 's/^/  /' || true
    ok "seeded"
}

# ------------------------------------------------------------------------------------------------
# export / verify
# ------------------------------------------------------------------------------------------------
cmd_export() {
    load_params
    step "export"
    python3 "$ROOT/script/export.py"
    ok "${EXPORT_DIR#"$ROOT"/}/deployments/${PROFILE}.json + ${EXPORT_DIR#"$ROOT"/}/abis/*.json"
}

cmd_verify() {
    load_params
    step "verify"
    bash "$ROOT/script/verify.sh"
}

cmd_build() {
    load_params
    step "build (siblings are compiled read-only, from $SIBLINGS_PREFIX/)"
    forge build
    ok "forge build ($SIBLINGS_PREFIX)"
}

cmd_test() {
    select_sibling_sources
    if [ "$PINNED" = "1" ]; then
        ensure_pinned
    fi
    env -u FOUNDRY_LIBRARIES forge build --force --deny warnings
    python3 test/deploy_scripts_test.py
}

cmd_clean() {
    load_params
    # Never leave an anvil running without its pid file: the next bootstrap would either attach to
    # this used chain (reproducibility bug) or refuse it as "unknown". Stop only the chain this repo
    # started; a foreign process on the same port is left alone and reported by the next bootstrap.
    if [ -f "$ANVIL_PID_FILE" ]; then
        if ! cmd_stop; then
            warn "clean aborted before removing runtime or build artifacts because the recorded endpoint could not be safely proven"
            return 1
        fi
    fi
    step "clean (chain ${CHAIN_ID} on ${RPC_URL})"
    # .siblings-pinned/ is NOT removed: it is a checkout with git worktree registrations in the
    # siblings, not build output. Use `make unpin` for that (see README "Pinned siblings").
    if [ "$ANVIL_PORT" = "$DEFAULT_ANVIL_PORT" ]; then
        rm -rf "$ROOT/out" "$ROOT/cache" "$ROOT/broadcast"
        rm -rf "$DEPLOYMENTS_DIR" "$EXPORT_DIR/abis" "$LIBRARIES_JSON_FILE" "$EXPORT_DIR/VERIFIED.md"
        find "$ANVIL_DIR" -maxdepth 1 -type f -delete
        ok "removed out/ cache/ broadcast/ .anvil runtime files and exported artifacts (other ports' .anvil/<port>/ kept)"
    else
        rm -rf "$ANVIL_DIR"
        ok "removed ${ANVIL_DIR#"$ROOT"/} (runtime files, build and export)"
    fi
}

# ------------------------------------------------------------------------------------------------
# bootstrap
# ------------------------------------------------------------------------------------------------
cmd_bootstrap() {
    # Set before cmd_anvil: bootstrap refuses to reuse any running chain, and starts anvil in
    # automine mode so that one transaction == one block (deterministic addresses AND block numbers).
    export BOOTSTRAP_ACTIVE=1
    cmd_preflight
    cmd_fixture
    cmd_build
    cmd_anvil
    cmd_fresh
    cmd_multicall3
    cmd_libraries
    cmd_deploy
    cmd_seed
    cmd_export
    cmd_verify
    # The export is complete and deterministic; now hand the chain to the frontend with the
    # profile's block interval.
    enable_interval_mining
    local tree="live siblings (.siblings/)"
    [ "$PINNED" = "1" ] && tree="pinned siblings (.siblings-pinned/, siblings.lock)"
    printf "\n${GREEN}bootstrap complete${NC} - chain %s at %s, address book %s/deployments/%s.json, compiled against %s\n" \
        "$CHAIN_ID" "$RPC_URL" "${EXPORT_DIR#"$ROOT"/}" "$PROFILE" "$tree"
}

usage() {
    sed -n '2,32p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

main() {
    local cmd="${1:-}"
    case "$cmd" in
        preflight) cmd_preflight ;;
        fixture) cmd_fixture ;;
        anvil) cmd_anvil ;;
        check-owner) cmd_check_owner "${2:-}" ;;
        stop) cmd_stop ;;
        fresh) cmd_fresh ;;
        multicall3) cmd_multicall3 ;;
        libraries) cmd_libraries ;;
        deploy) cmd_deploy ;;
        seed) cmd_seed ;;
        export) cmd_export ;;
        verify) cmd_verify ;;
        build) cmd_build ;;
        test) cmd_test ;;
        clean) cmd_clean ;;
        bootstrap) cmd_bootstrap ;;
        '' | -h | --help | help) usage ;;
        *) die "unknown subcommand: $cmd (try --help)" ;;
    esac
}

main "$@"
