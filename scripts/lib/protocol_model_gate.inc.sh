#!/usr/bin/env bash
# Delegates to vendored copy to avoid drift.
source "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/vendor/ragnarok/lib/protocol_model_gate.inc.sh"
