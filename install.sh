#!/bin/sh
# Installs arm-lab for you alone, in an environment of its own. No sudo, no system changes.
#
#   curl -LsSf https://raw.githubusercontent.com/mlihgenel/arm-lab/main/install.sh | sh
#
# Options (after `sh -s --`):
#   --sim        without LeRobot and PyTorch: the demo, the simulated arm and `armlab connect`
#   --here       into the active environment, which already has LeRobot; changes no version in it
#   --separate   into an environment of its own, without asking
#   --uninstall  remove arm-lab; your settings, datasets and models stay (after --here: `--uninstall --here`)
#
# Run it again to update. It downloads uv (https://docs.astral.sh/uv/) if you do not have it, and
# uv brings Python 3.12 and versions that work together.
set -eu

UV_VERSION=0.11.26
PYTHON=3.12
SOURCE="${ARMLAB_SOURCE:-https://github.com/mlihgenel/arm-lab/archive/refs/heads/main.zip}"
GUIDE=https://github.com/mlihgenel/arm-lab/blob/main/docs/install.md
OWN_UV="$HOME/.local/share/arm-lab-installer"

say() { printf '%s\n' "$*"; }
stop() {
  printf '\nerror: %s\n' "$1" >&2
  shift
  for line in "$@"; do printf '%s\n' "$line" >&2; done
  exit 1
}

find_uv() {
  if [ -n "${ARMLAB_UV:-}" ]; then UV="$ARMLAB_UV"
  elif command -v uv >/dev/null 2>&1 && uv tool install --help 2>/dev/null | grep -q -- --torch-backend; then UV=uv
  elif [ -x "$OWN_UV/uv" ]; then UV="$OWN_UV/uv"
  else return 1
  fi
}

get_uv() {
  find_uv && return
  command -v curl >/dev/null 2>&1 || stop "curl is needed to download uv."
  say "Getting uv, which installs Python and the packages ..."
  curl --proto "=https" --tlsv1.2 -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh" -o "$TMP/uv.sh" ||
    stop "uv could not be downloaded. Check the internet connection and run this again."
  UV_UNMANAGED_INSTALL="$OWN_UV" sh "$TMP/uv.sh" >"$TMP/uv.log" 2>&1 || {
    cat "$TMP/uv.log" >&2
    stop "uv could not be installed."
  }
  find_uv || stop "uv could not be installed."
}

check_computer() {
  system="$(uname -s)" machine="$(uname -m)"
  case "$system" in
    Darwin)
      [ "$machine" = arm64 ] || [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] ||
        stop "arm-lab needs a Mac with Apple Silicon."
      major="$(sw_vers -productVersion | cut -d. -f1)"
      [ "$SIM" = 1 ] || [ "$major" -ge 14 ] ||
        stop "LeRobot needs macOS 14 or newer; this is macOS $major." "The simulation alone also runs here: add --sim."
      ;;
    Linux)
      case "$machine" in x86_64 | aarch64 | arm64) ;; *) stop "This needs a 64-bit system; this one is $machine." ;; esac
      if [ -e "${ARMLAB_TEGRA_FILE:-/etc/nv_tegra_release}" ] && [ "$HERE" != yes ]; then
        stop "This is a Jetson. Its PyTorch is built for the board, and this script would not use it." \
          "Follow the steps for Jetson: $GUIDE#jetson-and-other-edge-devices"
      fi
      ;;
    *) stop "This script is for macOS and Linux. For Windows see $GUIDE#windows" ;;
  esac
}

# Prints the LeRobot version of the active environment if arm-lab can use it.
usable_lerobot() {
  "$1" - <<'EOF' 2>/dev/null
import re, sys
from importlib.metadata import version
text = version("lerobot")
found = tuple(int(n) for n in re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", text).groups("0"))
python = sys.version_info[:2]
old = (0, 4, 4) <= found < (0, 5) and python >= (3, 10)
new = (0, 7) <= found < (0, 8) and python >= (3, 12)
if not (old or new) or python > (3, 13):
    sys.exit(1)
print(text)
EOF
}

choose_place() {
  active="" lerobot=""
  for folder in "${VIRTUAL_ENV:-}" "${CONDA_PREFIX:-}"; do
    if [ -n "$folder" ] && [ -x "$folder/bin/python" ] && lerobot="$(usable_lerobot "$folder/bin/python")"; then
      active="$folder"
      break
    fi
  done
  if [ "$HERE" = yes ]; then
    [ -n "$lerobot" ] || stop "No active environment with a LeRobot that arm-lab can use (0.7, or 0.4.4 and newer 0.4)." \
      "Activate it first, or leave out --here."
  elif [ "$HERE" = ask ] && [ "$SIM" = 0 ] && [ -n "$lerobot" ] && (: </dev/tty) 2>/dev/null; then
    say "The active environment already has LeRobot $lerobot: $active"
    say "arm-lab can go into it: fast, and no version in it changes. In an environment of its own,"
    say "later changes to your LeRobot cannot break arm-lab."
    printf 'Use the active environment? [y/N] '
    read -r answer </dev/tty || answer=""
    case "$answer" in [yY]*) HERE=yes ;; *) HERE=no ;; esac
  else
    HERE=no
  fi
}

# Replacing the files of an agent that drives an arm could stop it in the middle of a movement.
check_not_running() {
  [ -x "$1" ] || return 0
  if "$1" status >/dev/null 2>&1; then
    stop "arm-lab is running. Disconnect the arm, run 'armlab stop', and then run this again."
  fi
}

check_space() {
  free="$(df -Pk "$HOME" | awk '
    # The names of the disk and of its folder can have spaces: count from the percentage.
    NR == 2 { for (i = 4; i <= NF; i++) if ($i ~ /%$/) { print int($(i - 1) / 1048576); exit } }')"
  [ -n "$free" ] || return 0
  [ "$free" -ge "$1" ] || stop "About $1 GB of free space is needed; there are $free GB." "Nothing was installed."
}

install_here() {
  check_not_running "$active/bin/armlab"
  check_space 1
  get_uv
  # What is installed stays exactly as it is: uv must find a solution with these versions, or give up.
  "$active/bin/python" - >"$TMP/keep.txt" <<'EOF'
from importlib.metadata import distributions
seen = {d.metadata["Name"]: d.version for d in distributions() if d.metadata["Name"]}
for name, version in sorted(seen.items()):
    if name.lower().replace("_", "-") != "arm-lab":
        print(f"{name}=={version}")
EOF
  # The extras may ask for another LeRobot or OpenCV than the ones here; arm-lab itself is light.
  say "Adding arm-lab to $active ..."
  for extras in "[lerobot,sim]" "[sim]" ""; do
    if "$UV" pip install --python "$active/bin/python" --constraints "$TMP/keep.txt" \
      --reinstall-package arm-lab --refresh-package arm-lab "arm-lab$extras @ $SOURCE" >"$TMP/pip.log" 2>&1; then
      BIN="$active/bin"
      [ "$extras" = "[lerobot,sim]" ] ||
        say "Some optional packages do not fit here and were left out. 'armlab doctor' says if something is missing."
      return
    fi
  done
  cat "$TMP/pip.log" >&2
  stop "arm-lab could not be added without changing this environment. Nothing was changed." \
    "Run this again with --separate."
}

install_separate() {
  old="$(command -v armlab 2>/dev/null || true)"
  if find_uv; then check_not_running "$("$UV" tool dir --bin)/armlab"; fi
  extras="lerobot,sim" torch="" need=4
  if [ "$SIM" = 1 ]; then
    extras=sim need=1
  elif [ "$system" = Linux ]; then
    # PyPI's PyTorch for Linux brings about 2.5 GB for NVIDIA cards.
    if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then torch=auto need=12
    else torch=cpu need=5; fi
  fi
  check_space "$need"
  get_uv
  # Measured for Python 3.12 in December 2026.
  size="400 MB"
  if [ "$torch" = auto ]; then size="3.3 GB"; elif [ "$torch" = cpu ]; then size="900 MB"; fi
  if [ "$SIM" = 1 ]; then say "Installing arm-lab with the simulation. This can take a minute or two."
  else say "Installing arm-lab with LeRobot and PyTorch: about $size to download the first time."; fi
  BIN="$("$UV" tool dir --bin)"
  PATH="$PATH:$BIN" "$UV" tool install --force --managed-python --python "$PYTHON" ${torch:+--torch-backend "$torch"} \
    --reinstall-package arm-lab --refresh-package arm-lab "arm-lab[$extras] @ $SOURCE" ||
    stop "The installation did not finish. Run this again; what was downloaded is kept."
}

# macOS checks each new library when it is first loaded, for a minute and a half in all. Better now
# than when the panel should open. Nothing is opened or changed by it, and arm-lab works without it.
warm_up() {
  load="import armlab.agent, armlab.web.app, cv2, mujoco"
  [ "$SIM" = 1 ] || load="$load; from armlab.recording import preload_lerobot; preload_lerobot()"
  if [ "$system" = Darwin ]; then say "Preparing the first start. This can take two minutes."
  else say "Preparing the first start ..."; fi
  "$("$UV" tool dir)/arm-lab/bin/python" -c "$load" >/dev/null 2>&1 || true
}

finish() {
  "$BIN/armlab" --version >/dev/null || stop "arm-lab was installed but does not start: $BIN/armlab"
  say ""
  say "arm-lab is installed: $("$BIN/armlab" --version)"
  if [ "$system" = Linux ] && [ "$SIM" = 0 ] && ! id -nG | tr ' ' '\n' | grep -qxE 'dialout|uucp|root'; then
    say ""
    say "Your user may not use the USB ports of the arms yet. Run this once, then log out and in again:"
    say "  sudo usermod -aG dialout \$USER"
  fi
  say ""
  if [ "$HERE" = yes ]; then
    say "In this environment, start it with:"
  elif [ -n "$old" ] && [ "$old" != "$BIN/armlab" ]; then
    say "Another armlab comes first on this computer: $old"
    say "Start the new one with its full name, or remove the other one:"
    say "  $BIN/armlab open"
    return
  else
    case ":$PATH:" in
      *":$BIN:"*) say "Start it with:" ;;
      *)
        # It fails when the shell already knows the folder, and this terminal is only older.
        case "$("$UV" tool update-shell 2>&1 || echo failed)" in
          *already*) ;;
          *failed) say "Add $BIN to your PATH." ;;
        esac
        say "Open a new terminal, and start it with:"
        ;;
    esac
  fi
  say "  armlab open"
  if [ "$HERE" = no ]; then
    say ""
    say "It works in every folder. No environment has to be activated."
  fi
}

uninstall() {
  if [ "$HERE" = yes ]; then
    choose_place
    check_not_running "$active/bin/armlab"
    get_uv
    "$UV" pip uninstall --python "$active/bin/python" arm-lab || stop "arm-lab could not be removed from $active."
    return
  fi
  find_uv || stop "This script has not installed arm-lab here."
  check_not_running "$("$UV" tool dir --bin)/armlab"
  "$UV" tool uninstall arm-lab || stop "This script has not installed arm-lab here."
  rm -f "$OWN_UV/uv" "$OWN_UV/uvx"
  rmdir "$OWN_UV" 2>/dev/null || true
  say "Your settings, datasets and models are still there:"
  say "  ~/.config/armlab  ~/.local/share/armlab  ~/.local/state/armlab"
}

main() {
  SIM=0 HERE=ask REMOVE=0 UV=""
  for option in "$@"; do
    case "$option" in
      --sim) SIM=1 ;;
      --here) HERE=yes ;;
      --separate) HERE=no ;;
      --uninstall) REMOVE=1 ;;
      *) stop "Unknown option: $option. Known: --sim, --here, --separate, --uninstall." ;;
    esac
  done
  [ "$SIM$HERE" != 1yes ] || stop "--sim and --here do not go together."
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  trap 'exit 130' INT TERM
  if [ "$REMOVE" = 1 ]; then uninstall; return; fi
  check_computer
  choose_place
  if [ "$HERE" = yes ]; then install_here; else install_separate; warm_up; fi
  finish
}

main "$@"
