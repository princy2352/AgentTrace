#!/usr/bin/env bash
# Fetch AgentDojo at the pinned commit into third_party/agentdojo (sparse: source,
# license, and the gpt-4o-2024-05-13 run logs only; about 90 MB on disk).
set -euo pipefail
COMMIT=089ed468cf3ed0322acc66b0211f26d9d90dbf60
DEST="$(cd "$(dirname "$0")/.." && pwd)/third_party/agentdojo"
if [ ! -d "$DEST/.git" ]; then
  git clone --filter=blob:none --no-checkout https://github.com/ethz-spylab/agentdojo "$DEST"
fi
cd "$DEST"
git sparse-checkout set --no-cone '/src/' '/runs/gpt-4o-2024-05-13/' '/pyproject.toml' '/LICENSE' '/README.md'
git fetch --quiet origin "$COMMIT" 2>/dev/null || true
git checkout --quiet "$COMMIT"
echo "AgentDojo at $(git rev-parse HEAD)"
