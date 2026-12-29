# Phase control requires an explicit test port. Pass values as quoted shell variables.
SECONDS_PER_BLOCK ?= 1
BLOCKS ?= 1
export SECONDS_PER_BLOCK BLOCKS

PHASE_CLI = python3 script/phase.py --port "$$ANVIL_PORT" $(if $(filter 1,$(JSON)),--json)

.PHONY: phase phase-status phase-pause phase-auto phase-resume phase-speed phase-mine phase-next phase-sync phase-sample
phase: phase-status

phase-status phase-pause phase-auto phase-resume:
	@$(PHASE_CLI) $(@:phase-%=%)

phase-speed:
	@$(PHASE_CLI) speed "$$SECONDS_PER_BLOCK"

phase-mine:
	@$(PHASE_CLI) mine "$$BLOCKS" --seconds "$$SECONDS_PER_BLOCK"

phase-next phase-sync phase-sample:
	@$(PHASE_CLI) $(@:phase-%=%) --seconds "$$SECONDS_PER_BLOCK"
