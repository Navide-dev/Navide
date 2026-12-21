#!/usr/bin/env bash
# Stage the files of a `plugin-packages-<version>` GitHub Release, the only
# channel the public plugin packages are distributed through (they are not
# published to npm or PyPI; docs/en-US/build-for-navide.md).
#
#   scripts/stage-plugin-packages-release.sh [--skip-build]
#
# It runs the dry runs of scripts/publish-public-packages.sh (the three npm
# tarballs, checked and packed into dist/npm/) and
# scripts/publish-python-plugin-sdk.sh (the Python SDK wheel and sdist, into
# dist/pypi/), copies the archives into dist/plugin-packages-<version>/ and
# writes SHA256SUMS and a notes.md listing each file and its SHA-256.
#
# It never uploads, tags or publishes anything and never reads a token. It
# ends by printing the `gh release create` command a maintainer runs after the
# release is approved; creating the release is a separate, deliberate step.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

NPM_ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-build) NPM_ARGS+=(--skip-build) ;;
    -h|--help) sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

VERSION="$(node -p "require('./packages/plugin-sdk/package.json').version")"
PY_VERSION="$(sed -n 's/^API_VERSION = "\(.*\)"$/\1/p' backend/navide_plugin_sdk/__init__.py)"
TAG="plugin-packages-$VERSION"
OUT="$ROOT/dist/$TAG"

# Every file that names the npm tarballs must name this version: an old
# address would send authors to an older release, and nothing rewrites these
# files on a version bump. Change them all with the version, then stage.
VERSIONED_FILES=(
  docs/en-US/build-for-navide.md
  docs/en-US/marketplace-publishing.md
  docs/en-US/plugin-development-v2.md
  backend/agent_team_backend/bundled_skills/plugin-authoring/SKILL.md
  examples/hello-plugin/package.json
  examples/third-party-files/package.json
  packages/plugin-contracts/README.md
  packages/plugin-ui/README.md
)
STALE="$(grep -HnoE 'navide-plugin-(contracts|sdk|ui)-[0-9]+\.[0-9]+\.[0-9]+\.tgz' "${VERSIONED_FILES[@]}" \
  | grep -vE -- "-${VERSION//./\\.}\.tgz\$" || true)"
if [[ -n "$STALE" ]]; then
  echo "These tarball names are not $VERSION; update them with the version:" >&2
  echo "$STALE" >&2
  exit 1
fi

scripts/publish-public-packages.sh "${NPM_ARGS[@]+"${NPM_ARGS[@]}"}"
scripts/publish-python-plugin-sdk.sh

rm -rf "$OUT"
mkdir -p "$OUT"
FILES=(
  "dist/npm/navide-plugin-contracts-$VERSION.tgz"
  "dist/npm/navide-plugin-sdk-$VERSION.tgz"
  "dist/npm/navide-plugin-ui-$VERSION.tgz"
  "dist/pypi/navide_plugin_sdk-$PY_VERSION-py3-none-any.whl"
  "dist/pypi/navide_plugin_sdk-$PY_VERSION.tar.gz"
)
for file in "${FILES[@]}"; do
  if [[ ! -f "$file" ]]; then
    echo "missing $file after the dry runs" >&2
    exit 1
  fi
  cp "$file" "$OUT/"
done

(cd "$OUT" && shasum -a 256 -- *.tgz *.whl *.tar.gz > SHA256SUMS)

# The guide publishes the npm tarballs' sums for users to compare downloads
# with. They are written when the version is bumped, so any later change to a
# package's source changes its tarball and leaves the guide wrong; refuse to
# stage a release whose guide does not match the bytes staged here.
GUIDE=docs/en-US/build-for-navide.md
TGZ_RE="^[0-9a-f]{64}  navide-plugin-(contracts|sdk|ui)-${VERSION//./\\.}\\.tgz\$"
if ! diff <(grep -E "$TGZ_RE" "$OUT/SHA256SUMS" | sort) <(grep -E "$TGZ_RE" "$GUIDE" | sort) > /dev/null; then
  echo "$GUIDE does not list the SHA-256 sums of the staged $VERSION tarballs." >&2
  echo "Staged:" >&2
  grep -E "$TGZ_RE" "$OUT/SHA256SUMS" | sort >&2
  echo "In $GUIDE:" >&2
  grep -E "$TGZ_RE" "$GUIDE" | sort >&2 || true
  exit 1
fi

{
  echo "The public Navide plugin packages, $VERSION (Python SDK $PY_VERSION)."
  echo
  echo "They are distributed only through this release. Install them as"
  echo "docs/en-US/build-for-navide.md describes, and compare each download"
  echo "with \`shasum -a 256\`:"
  echo
  echo '```text'
  cat "$OUT/SHA256SUMS"
  echo '```'
} > "$OUT/notes.md"

echo
echo "=== Staged $TAG in dist/$TAG ==="
ls -l "$OUT"
echo
echo "Nothing was uploaded. After the release is approved:"
echo "  gh release create $TAG --title \"Plugin packages $VERSION\" --notes-file dist/$TAG/notes.md \\"
echo "    dist/$TAG/*.tgz dist/$TAG/*.whl dist/$TAG/*.tar.gz dist/$TAG/SHA256SUMS"
