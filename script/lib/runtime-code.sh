#!/usr/bin/env bash

# runtime_code_evidence <address>
#
# Reads runtime bytecode once from the selected RPC_URL and prints:
#   <size in bytes><TAB><lowercase Keccak-256 digest>
# Empty, non-canonical, or failed responses and invalid digests return non-zero.
runtime_code_evidence() {
    local code size digest

    code="$(cast code "$1" --rpc-url "$RPC_URL" 2>/dev/null)" || return 1
    [[ "$code" =~ ^0x([0-9a-f]{2})+$ ]] || return 1

    size=$(( (${#code} - 2) / 2 ))
    digest="$(cast keccak "$code" 2>/dev/null)" || return 1
    [[ "$digest" =~ ^0x[0-9a-f]{64}$ ]] || return 1

    printf '%s\t%s\n' "$size" "$digest"
}
