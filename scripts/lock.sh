#!/bin/sh
# Regenerate requirements.lock: every runtime dependency of the server image,
# pinned to an exact version with its PyPI hashes. The Dockerfile installs it
# with --require-hashes, so a deploy builds exactly what was tested, and CI
# (python-tests.yml) installs the same set.
#
# Run after changing [project].dependencies in pyproject.toml, or to take
# upgrades (add --upgrade, or --upgrade-package flyfun-common for one package).
# Needs uv (https://docs.astral.sh/uv/). Resolves for the image's Python and
# Linux, whatever machine it runs on.
set -eu
cd "$(dirname "$0")/.."
exec uv pip compile pyproject.toml \
    --python-version 3.13 \
    --python-platform linux \
    --generate-hashes \
    --quiet \
    --custom-compile-command "scripts/lock.sh" \
    --output-file requirements.lock \
    "$@"
