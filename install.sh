#!/usr/bin/env bash
# Install the AI Image Gen (gimp-pyrogen) plugin into your GIMP plug-ins directory.
#
#   ./install.sh                         # symlink into the newest ~/.config/GIMP/3.*
#   ./install.sh --copy                  # copy instead of symlink
#   ./install.sh --config-dir <path>     # install into a specific GIMP config dir
#
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_NAME="gimp-pyrogen"          # must match gimp-pyrogen.py's basename
MODE="symlink"
CONFIG_DIR=""

while [ $# -gt 0 ]; do
  case "$1" in
    --copy) MODE="copy"; shift ;;
    --config-dir) CONFIG_DIR="${2:?--config-dir needs a path}"; shift 2 ;;
    -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

# Auto-detect the newest GIMP 3.x config dir if not given.
if [ -z "$CONFIG_DIR" ]; then
  CONFIG_DIR="$(ls -d "$HOME"/.config/GIMP/3.* 2>/dev/null | sort -V | tail -1 || true)"
fi
if [ -z "$CONFIG_DIR" ] || [ ! -d "$CONFIG_DIR" ]; then
  echo "Could not find a GIMP 3.x config dir under ~/.config/GIMP/." >&2
  echo "Run GIMP 3 once to create it, or pass --config-dir <path>." >&2
  exit 1
fi

DEST_PARENT="$CONFIG_DIR/plug-ins"
DEST="$DEST_PARENT/$PLUGIN_NAME"
mkdir -p "$DEST_PARENT"

# Remove any existing install (symlink or dir).
if [ -L "$DEST" ] || [ -e "$DEST" ]; then
  echo "Removing existing $DEST"
  rm -rf "$DEST"
fi

if [ "$MODE" = "symlink" ]; then
  ln -s "$REPO_DIR" "$DEST"
  echo "Symlinked $DEST -> $REPO_DIR"
else
  mkdir -p "$DEST"
  cp "$REPO_DIR/$PLUGIN_NAME.py" "$DEST/$PLUGIN_NAME.py"
  echo "Copied plugin to $DEST"
fi

chmod +x "$REPO_DIR/$PLUGIN_NAME.py"

echo
echo "Installed into: $CONFIG_DIR"
echo "Next: set up credentials (see README) and restart GIMP."
echo "  Google: ~/.google_ai_credentials   OpenAI: ~/.openai_credentials"
