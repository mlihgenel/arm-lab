#!/bin/sh
# arm-lab is no longer installed with this script. It says how it is done now, and it still removes
# what it installed up to version 0.2:
#
#   curl -LsSf https://raw.githubusercontent.com/mlihgenel/arm-lab/main/install.sh | sh -s -- --uninstall
#
# Version 0.2 names this address in its messages. The file goes away with 0.4.
set -eu

OWN_UV="$HOME/.local/share/arm-lab-installer" # the uv that this script downloaded, if there was none

say() { printf '%s\n' "$*"; }

uninstall() {
  if [ -x "$OWN_UV/uv" ]; then uv="$OWN_UV/uv"; else uv=uv; fi
  command -v "$uv" >/dev/null 2>&1 || { say "This script has not installed arm-lab here."; exit 1; }
  if "$("$uv" tool dir --bin)/armlab" status >/dev/null 2>&1; then
    say "arm-lab is running. Disconnect the arm, run 'armlab stop', and then do this again."
    exit 1
  fi
  "$uv" tool uninstall arm-lab || { say "This script has not installed arm-lab here."; exit 1; }
  rm -f "$OWN_UV/uv" "$OWN_UV/uvx"
  rmdir "$OWN_UV" 2>/dev/null || true
  say "Your settings, datasets and models are still there:"
  say "  ~/.config/armlab  ~/.local/share/armlab  ~/.local/state/armlab"
}

main() {
  if [ "${1:-}" = --uninstall ]; then uninstall; return; fi
  say "arm-lab now lives in a folder of its own, with everything it needs inside. To install it:"
  say ""
  say "  git clone https://github.com/mlihgenel/arm-lab.git"
  say "  cd arm-lab"
  say "  make start"
  say ""
  say "For real arms, 'make arms' adds LeRobot. Your settings, datasets and models are found again."
  say "To remove what this script installed before, end the old line with: | sh -s -- --uninstall"
  say "Nothing was installed or changed now."
  exit 1
}

main "$@"
