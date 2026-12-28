#!/usr/bin/env bash
# Package one or all OBS templates into dist/*.zip for direct download.
# Keep one current, versioned zip per template.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEMPLATES="$ROOT/templates"
DIST="$ROOT/dist"

usage() {
  echo "Usage: $0 [template-id]"
  echo "  No args — package every template under templates/"
  echo "  Example: $0 nebula-vibe-desk"
  exit 1
}

package_one() {
  local id="$1"
  local dir="$TEMPLATES/$id"
  local manifest="$dir/manifest.json"

  if [[ ! "$id" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]]; then
    echo "error: invalid template id: $id" >&2
    exit 1
  fi
  if [[ ! -d "$dir" ]]; then
    echo "error: template not found: $id" >&2
    exit 1
  fi
  if [[ ! -f "$manifest" ]]; then
    echo "error: missing manifest.json in $id" >&2
    exit 1
  fi

  local version
  version="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["version"])' "$manifest")"
  if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "error: invalid manifest version in $id" >&2
    exit 1
  fi
  local zip_name="${id}-v${version}.zip"

  "$ROOT/scripts/sync-shared.sh" "$id"
  local builder="$ROOT/scripts/build-${id}-scene.py"
  if [[ -f "$builder" ]]; then
    python3 "$builder"
  elif [[ "$id" == "nebula-vibe-desk" ]]; then
    python3 "$ROOT/scripts/build-scene.py"
  fi
  "$ROOT/scripts/generate-installers.sh" >/dev/null

  # Zip contents at archive root (not nested in templates/id/)
  (cd "$dir" && zip -qr "$STAGING/$zip_name" . \
    -x ".*" "*/.*" \
    "branding.user.json" "*/branding.user.json" \
    "branding-override.json" "*/branding-override.json" \
    "install-local-default.py" "*/install-local-default.py" \
    "private-patterns.local" "*/private-patterns.local" \
    "level-live.json" "*/level-live.json" \
    "venv/*" "*/venv/*" \
    "work/*" "*/work/*" \
    "__pycache__/*" "*/__pycache__/*" \
    "*.pyc" "*.log" "*.pid" "*.tmp")
}

publish_one() {
  local candidate="$1"
  local zip_name="${candidate##*/}"
  local id="${zip_name%-v*}"
  local out="$DIST/$zip_name"
  local old_zip

  mv -f "$candidate" "$out"
  for old_zip in "$DIST/${id}-v"*.zip; do
    [[ "$old_zip" == "$out" ]] && continue
    [[ "${old_zip##*/}" =~ ^${id}-v[0-9]+\.[0-9]+\.[0-9]+\.zip$ ]] || continue
    rm -f "$old_zip"
  done
  echo "created $out"
}

[[ "${1:-}" == "-h" || "${1:-}" == "--help" ]] && usage

mkdir -p "$DIST"
STAGING="$(mktemp -d "$DIST/.package.XXXXXXXX")"
trap 'rm -rf "$STAGING"' EXIT
shopt -s nullglob

if [[ $# -eq 0 ]]; then
  for dir in "$TEMPLATES"/*/; do
    base="$(basename "$dir")"
    [[ "$base" == _* ]] && continue
    package_one "$base"
  done
else
  package_one "$1"
fi

"$ROOT/scripts/validate.sh" "$STAGING"
for candidate in "$STAGING"/*.zip; do
  publish_one "$candidate"
done
"$ROOT/scripts/generate-readme-downloads.sh"
