#!/usr/bin/env bash
# Decide which tag this build gets. Prints GitHub Actions outputs (tag=, new=, previous=) on stdout
# and notes for humans on stderr. tag is empty when there is nothing to publish.
#   INPUT_TAG set  -> republish that existing tag.
#   otherwise      -> vX.Y.Z-en.N, where X.Y.Z is the TOC version and N the next English build,
#                     unless the addon folders are identical to the newest v*-en.* tag.
set -euo pipefail
cd "$(dirname "$0")/.."
git fetch --tags --quiet 2>/dev/null || true
if [ -n "${INPUT_TAG:-}" ]; then
  printf 'tag=%s\nnew=false\nprevious=\n' "$INPUT_TAG"
  exit 0
fi
version=$(grep -m1 '^## Version:' DungeonsForever/DungeonsForever.toc | tr -d '\r' | awk '{print $3}')
previous=$(git tag -l 'v*-en.*' --sort=-creatordate | head -n1)
if [ -n "$previous" ] && git diff --quiet "$previous" HEAD -- DF_CNLocale 'DungeonsForever*'; then
  echo "Addon folders are identical to $previous; nothing to publish." >&2
  printf 'tag=\nnew=false\nprevious=%s\n' "$previous"
  exit 0
fi
last=$(git tag -l "v${version}-en.*" | sed 's/.*-en\.//' | sort -n | tail -n1)
printf 'tag=v%s-en.%s\nnew=true\nprevious=%s\n' "$version" "$(( ${last:-0} + 1 ))" "$previous"
