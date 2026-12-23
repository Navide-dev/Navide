#!/usr/bin/env bash
# Backfill dl.navide.dev with the releases that shipped before the mirror
# existed: v0.1.40 through v0.2.1, macOS arm64 only. The release catalog
# (scripts/build-release-catalog.mjs) already points at their mirror URLs;
# until this has run the App falls back to GitHub for them.
#
# .github/workflows/mirror.yml cannot do these: it requires all three
# latest*.yml, and these releases only have latest-mac.yml. So this copies
# them the way that workflow does — every GitHub asset of the release, byte
# for byte, to releases/<tag>/ with the same content types plus a SHA256SUMS,
# then reads each file back from dl.navide.dev and compares. Before uploading,
# every file named in latest-mac.yml must match its sha512 there. It never
# touches releases/latest/.
#
# Dry run by default: lists every file and the total size, downloads nothing
# and uploads nothing. --execute does the copy, one release at a time in a
# temporary folder that is deleted after each release, and skips a release
# whose SHA256SUMS the mirror already serves. SHA256SUMS is uploaded last,
# after every file has been read back, so it marks a finished release: a run
# that failed halfway leaves none, and the next run redoes that release. AWS credentials come from the
# caller's environment (the mirror's own role); this script never reads them.
#
# Usage: scripts/backfill-release-mirror.sh [--from v0.1.40] [--to v0.2.1] [--execute]
set -Eeuo pipefail

REPO="Navide-dev/Navide"
# v0.1.65-v0.1.75's latest-mac.yml repeats the ZIP's sha512 and size on the
# DMG entry; the DMG's real values are in this file (see
# scripts/build-release-catalog.mjs, correctMacManifest).
OVERRIDES="${RELEASE_DMG_OVERRIDES:-$(cd "$(dirname "$0")" && pwd)/release-dmg-overrides.json}"
BUCKET="${MIRROR_BUCKET:-navide-releases}"
SITE="https://dl.navide.dev/releases"
from="v0.1.40"
to="v0.2.1"
execute=false

while [ "$#" -gt 0 ]; do
  case "$1" in
    --from) from="$2"; shift 2 ;;
    --to) to="$2"; shift 2 ;;
    --execute) execute=true; shift ;;
    *) echo "usage: $0 [--from vX.Y.Z] [--to vX.Y.Z] [--execute]" >&2; exit 2 ;;
  esac
done
for tag in "${from}" "${to}"; do
  [[ "${tag}" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "not a release tag: ${tag}" >&2; exit 2; }
done

# "a <= b" for vX.Y.Z tags.
version_le() {
  [ "$(printf '%s\n%s\n' "${1#v}" "${2#v}" | sort -V | head -n1)" = "${1#v}" ]
}

# Tag, then one "name<TAB>size" line per asset, for every release in range.
releases="$(gh api --paginate "repos/${REPO}/releases?per_page=100" \
  --jq '.[] | select(.draft | not) | select(.tag_name | test("^v[0-9]+\\.[0-9]+\\.[0-9]+$")) | [.tag_name, ([.assets[] | "\(.name)\t\(.size)"] | join("\n"))] | @json')"

tags=()
while IFS= read -r row; do
  tag="$(jq -r '.[0]' <<<"${row}")"
  if version_le "${from}" "${tag}" && version_le "${tag}" "${to}"; then tags+=("${tag}"); fi
done <<<"${releases}"
if [ "${#tags[@]}" -eq 0 ]; then
  echo "no releases between ${from} and ${to}" >&2
  exit 1
fi

assets_of() {
  local tag="$1"
  while IFS= read -r row; do
    if [ "$(jq -r '.[0]' <<<"${row}")" = "${tag}" ]; then jq -r '.[1]' <<<"${row}"; return; fi
  done <<<"${releases}"
}

total=0
files=0
mode="DRY RUN (nothing is downloaded or uploaded; pass --execute to copy)"
[ "${execute}" = true ] && mode="EXECUTE"
echo "Backfill ${from}..${to} to s3://${BUCKET}/releases/<tag>/ — ${mode}"

for tag in "${tags[@]}"; do
  release_bytes=0
  while IFS=$'\t' read -r name size; do
    [ -n "${name}" ] || continue
    printf '  %-10s %-44s %12s\n' "${tag}" "${name}" "${size}"
    release_bytes=$((release_bytes + size))
    files=$((files + 1))
  done <<<"$(assets_of "${tag}")"
  total=$((total + release_bytes))

  [ "${execute}" = true ] || continue

  if curl -fsI "${SITE}/${tag}/SHA256SUMS" >/dev/null 2>&1; then
    echo "  ${tag}: already on the mirror, skipped"
    continue
  fi
  avail_kb="$(df -Pk "${TMPDIR:-/tmp}" | awk 'NR==2 {print $4}')"
  if [ $((avail_kb * 1024)) -lt $((release_bytes * 2 + 2 * 1024 * 1024 * 1024)) ]; then
    echo "not enough free space for ${tag}; stopped" >&2
    exit 1
  fi

  work="$(mktemp -d "${TMPDIR:-/tmp}/backfill-${tag}.XXXXXX")"
  trap 'rm -rf "${work}"' EXIT
  gh release download "${tag}" --repo "${REPO}" --dir "${work}/files"

  # Every installer the updater manifest names must match its sha512.
  manifest="${work}/files/latest-mac.yml"
  [ -f "${manifest}" ] || { echo "${tag}: latest-mac.yml missing; stopped" >&2; exit 1; }
  expected="$(awk '/^  - url: /{u=$3} /^    sha512: /{if (u) print u, $2; u=""}' "${manifest}")"
  zip_sha="$(awk '$1 ~ /-arm64\.zip$/ {print $2}' <<<"${expected}")"
  dmg_name="$(awk '$1 ~ /-arm64\.dmg$/ {print $1}' <<<"${expected}")"
  dmg_sha="$(awk '$1 ~ /-arm64\.dmg$/ {print $2}' <<<"${expected}")"
  dmg_size=""
  if [ -n "${dmg_sha}" ] && [ "${dmg_sha}" = "${zip_sha}" ]; then
    # A DMG entry repeating the ZIP is a manifest error: take the DMG's
    # values from the overrides, or stop.
    dmg_sha="$(jq -r --arg v "${tag#v}" '.[$v].sha512 // empty' "${OVERRIDES}")"
    dmg_size="$(jq -r --arg v "${tag#v}" '.[$v].size // empty' "${OVERRIDES}")"
    if [ -z "${dmg_sha}" ] || [ -z "${dmg_size}" ]; then
      echo "${tag}: ${dmg_name} repeats the zip's sha512 in latest-mac.yml and has no entry in release-dmg-overrides.json; stopped" >&2
      exit 1
    fi
    echo "  ${tag}: ${dmg_name} checked against release-dmg-overrides.json"
  fi
  verified=0
  while read -r url sha; do
    [ -n "${url}" ] || continue
    if [ "${url}" = "${dmg_name}" ]; then
      sha="${dmg_sha}"
      if [ -n "${dmg_size}" ] && [ "$(wc -c < "${work}/files/${url}" | tr -d ' ')" != "${dmg_size}" ]; then
        echo "${tag}: ${url} does not match its size in release-dmg-overrides.json; stopped" >&2
        exit 1
      fi
    fi
    actual="$(openssl dgst -sha512 -binary "${work}/files/${url}" | base64 | tr -d '\n')"
    if [ "${actual}" != "${sha}" ]; then
      echo "${tag}: ${url} does not match its expected sha512; stopped" >&2
      exit 1
    fi
    verified=$((verified + 1))
  done <<<"${expected}"
  # A manifest this cannot read would otherwise verify nothing and pass.
  if [ "${verified}" -eq 0 ]; then
    echo "${tag}: no installer in latest-mac.yml could be verified; stopped" >&2
    exit 1
  fi

  (cd "${work}/files" && shasum -a 256 -- * > "../SHA256SUMS")
  # Installers first, then the manifest, then (after the read-back) the
  # SHA256SUMS completion mark.
  aws s3 sync "${work}/files" "s3://${BUCKET}/releases/${tag}/" \
    --exclude '*.yml' --content-type 'application/octet-stream' --no-progress
  aws s3 sync "${work}/files" "s3://${BUCKET}/releases/${tag}/" \
    --exclude '*' --include '*.yml' --content-type 'application/x-yaml' --no-progress

  # Read back what the mirror serves before marking the release done.
  mkdir -p "${work}/check"
  while read -r _ name; do
    curl -fsSL --retry 3 -o "${work}/check/${name}" "${SITE}/${tag}/${name}"
  done < "${work}/SHA256SUMS"
  (cd "${work}/check" && shasum -a 256 -c "../SHA256SUMS")
  aws s3 cp "${work}/SHA256SUMS" "s3://${BUCKET}/releases/${tag}/SHA256SUMS" \
    --content-type 'text/plain' --no-progress

  rm -rf "${work}"
  trap - EXIT
  echo "  ${tag}: mirrored and verified"
done

echo "${#tags[@]} releases, ${files} files, ${total} bytes ($(awk -v b="${total}" 'BEGIN {printf "%.2f", b / 1024 / 1024 / 1024}') GiB)"
