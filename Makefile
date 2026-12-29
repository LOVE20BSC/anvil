# Local-chain deployment for the LOVE20BSC protocol stack.
#
# Every target is a thin wrapper over script/local.sh, which is the place to look for what actually
# happens. `make bootstrap` is the one command: it starts anvil and ends with a verified, seeded
# chain plus the export the frontend consumes.
#
# Frequently used overrides (exported to the scripts, they win over params/anvil31337_dev/*.params):
#   make bootstrap PORT=8555     # run the chain on another port (moves ANVIL_PORT and RPC_URL).
#                                # Runtime state, Foundry output and export live in .anvil/8555/.
#   EXPORT_DIR="$PWD/export" make bootstrap PORT=8698
#                                # publish that non-default-port run as the default export/ (README §5)
#   make bootstrap HOST=127.0.0.2
#   PORT=8555 make stop | make clean | make anvil     # same port override for every target
#   make deploy PROFILE=anvil31337_dev
#
# Sibling sources: `make bootstrap` compiles the live sibling checkouts through .siblings/ (every edit
# shows up immediately). `make pin` then `make bootstrap PINNED=1` compiles the read-only worktrees
# created from the commits in siblings.lock instead, so a sibling that is mid-change cannot break the
# local chain. `make pin-status` shows what is pinned, `make unpin` removes the worktrees, and
# `make pin-lock` bumps the lock (see README "Pinned siblings").
SHELL := /bin/bash
.DEFAULT_GOAL := help

PROFILE ?= anvil31337_dev
LOCAL := bash script/local.sh

# An exported PORT/HOST wins over network.params (script/lib/params.sh honours these two keys).
ifneq ($(strip $(PORT)),)
export ANVIL_PORT := $(PORT)
endif
ifneq ($(strip $(HOST)),)
export ANVIL_HOST := $(HOST)
endif
export PROFILE

include script/phase.mk

# PINNED=0 (the default) is the live sibling checkouts; PINNED=1 is .siblings-pinned/ (make pin).
# Exported so script/local.sh can branch on it for `make bootstrap PINNED=1`, exactly like PORT.
PINNED ?= 0
export PINNED

.PHONY: help bootstrap build preflight fixture anvil stop fresh multicall3 libraries deploy seed export verify test clean all pin pin-status unpin pin-lock

help:
	@echo "LOVE20BSC local chain (profile: $(PROFILE))"
	@echo ""
	@echo "  make bootstrap     build + start a fresh anvil + Multicall3 + libraries + deploy + seed + export + verify"
	@echo ""
	@echo "  Individual steps (the order bootstrap runs them in):"
	@echo "    make preflight   toolchain, sibling checkouts, dex artifacts, Multicall3 tx checksum"
	@echo "    make fixture     (re)generate the selected port's airdrop snapshot"
	@echo "    make anvil       start anvil with the flags in params/$(PROFILE)/network.params (reuse allowed)"
	@echo "    make fresh       assert deployer nonce 0 + no Multicall3 (bootstrap also pins block 0)"
	@echo "    make build       forge build (compiles the siblings read-only)"
	@echo "    make multicall3  deploy Multicall3 at 0xcA11bde05977b3631167028862bE2a173976CA11"
	@echo "    make libraries   deploy the linked libraries for the selected Action source"
	@echo "    make deploy      deploy WETH + UniswapV2 + core (incl. AirdropDistributor) + action + group-chat"
	@echo "    make seed        advance to the claim round, airdrop claims, MemberNFTs, liquidity, ETH balances"
	@echo "    make export      write the selected port's address book and ABIs (needs the running node)"
	@echo "    make verify      cast assertions over every exported address -> VERIFIED.md in its export"
	@echo ""
	@echo "  make test          rebuild unlinked artifacts (forge build --force --deny warnings), then run the deploy-script suite"
	@echo ""
	@echo "  make stop          stop the anvil this repo started (default port; non-default .anvil/<port>/)"
	@echo "  make clean         stop this repo's anvil; remove the selected port's build, export and runtime state"
	@echo ""
	@echo "  make bootstrap PORT=8571    start an isolated chain with output in .anvil/8571/"
	@echo "  make scenarios PORT=8571    prepare six member roles, actions, votes and partner rewards"
	@echo "  make scenarios-chat PORT=8571   activate the group chat and post three messages"
	@echo "  make scenarios-check PORT=8571  reconcile the on-chain scenario"
	@echo "  make phase PORT=8571        inspect phases and mining (see PHASE.md for controls)"
	@echo "  EXPORT_DIR=\"\$$PWD/export\" make bootstrap PORT=8698"
	@echo "                              publish that run's export into the default export/ (README §5)"
	@echo ""
	@echo "  Pinned siblings (opt-in; PINNED=0 below is the default and unchanged):"
	@echo "    make pin                        create .siblings-pinned/<repo> git worktrees at siblings.lock"
	@echo "    make pin-status                 lock vs pinned vs live HEAD, per sibling repo"
	@echo "    make bootstrap PINNED=1         build/deploy from the pinned worktrees instead of .siblings/"
	@echo "    make unpin                      git worktree remove them (Sibling repos stay untouched)"
	@echo "    make pin-lock                   rewrite siblings.lock from the live HEADs (bump; refuses if dirty)"

bootstrap:
	@$(LOCAL) bootstrap

all: bootstrap

build:
	@$(LOCAL) build

preflight:
	@$(LOCAL) preflight

fixture:
	@$(LOCAL) fixture

anvil:
	@$(LOCAL) anvil

fresh:
	@$(LOCAL) fresh

stop:
	@$(LOCAL) stop

multicall3:
	@$(LOCAL) multicall3

libraries:
	@$(LOCAL) libraries

deploy:
	@$(LOCAL) deploy

seed:
	@$(LOCAL) seed

export:
	@$(LOCAL) export

verify:
	@$(LOCAL) verify

# The deploy-script suite pins the exported library set from the executors' linkReferences, so it
# must read *unlinked* artifacts. A deployment compiles DeployLocal with FOUNDRY_LIBRARIES and
# overwrites out/ with linked artifacts, whose linkReferences is empty; the suite would then report
# that none of the five libraries is linked. Always rebuild unlinked first — no library arguments
# here on purpose — and only then run the suite.
test:
	@$(LOCAL) test

clean:
	@$(LOCAL) clean

# Pinned siblings (see README "Pinned siblings"). `make clean` deliberately leaves .siblings-pinned/
# alone: those are checkouts with git-worktree registrations, not build output.
pin:
	@bash script/pin-siblings.sh pin

pin-status:
	@bash script/pin-siblings.sh status

unpin:
	@bash script/pin-siblings.sh clean

pin-lock:
	@bash script/pin-siblings.sh relock

.PHONY: scenarios scenarios-check
scenarios:
	@python3 script/scenarios.py

scenarios-check:
	@python3 script/scenarios.py --check

.PHONY: scenarios-chat
scenarios-chat:
	@python3 script/scenarios.py --chat
