#!/bin/sh
# Builds out/immichdeck.zip for Decky's "Install Plugin from ZIP or URL".
set -e
cd "$(dirname "$0")"
pnpm install --frozen-lockfile
pnpm run build
rm -rf out && mkdir -p out/immichdeck
cp -r plugin.json package.json main.py py_modules dist LICENSE README.md THIRD_PARTY_NOTICES.md out/immichdeck/
rm -rf out/immichdeck/dist/*.map out/immichdeck/py_modules/immichdeck/__pycache__
(cd out && zip -qr immichdeck.zip immichdeck)
echo "Built out/immichdeck.zip"
