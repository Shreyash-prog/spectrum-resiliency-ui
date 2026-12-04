#!/usr/bin/env bash
# Build the offline release bundle: app (committed files) + Python 3.11 + wheels.
#   bash deploy/build_bundle.sh <python-tar.gz> <wheels-dir> <out-dir>
# The Python tarball is a python-build-standalone "install_only" build for
# x86_64-unknown-linux-gnu (needs glibc >= 2.17, so it runs on RHEL 7).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTGZ="$1"; WHEELS="$2"; OUT="$3"
VERSION="$(grep -m1 -E '^\s*version:' "${REPO}/config/app_config.yaml" | awk '{print $2}' | tr -d '"')"
NAME="cox-eh-studio-${VERSION}"
PYVER="$(tar -xzOf "${PYTGZ}" python/lib/pkgconfig/python3.pc 2>/dev/null | awk -F': ' '/^Version/{print $2}')"
STAGE="$(mktemp -d)"
mkdir -p "${STAGE}/${NAME}"
git -C "${REPO}" archive --format=tar HEAD | tar -xf - -C "${STAGE}/${NAME}"
mkdir -p "${STAGE}/${NAME}/deploy/runtime" "${STAGE}/${NAME}/deploy/wheels"
cp "${PYTGZ}" "${STAGE}/${NAME}/deploy/runtime/cpython-${PYVER:-3.11}-x86_64-linux-gnu.tar.gz"
cp "${WHEELS}"/*.whl "${STAGE}/${NAME}/deploy/wheels/"
( cd "${STAGE}/${NAME}/deploy/wheels" && ls *.whl > ../wheels.txt )
mkdir -p "${OUT}"
tar -C "${STAGE}" -czf "${OUT}/${NAME}.tar.gz" "${NAME}"
( cd "${OUT}" && sha256sum "${NAME}.tar.gz" > "${NAME}.tar.gz.sha256" )
rm -rf "${STAGE}"
ls -la "${OUT}/${NAME}.tar.gz"
