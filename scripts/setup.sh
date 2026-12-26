#!/bin/sh
# Sets up arm-lab in this folder and opens it. Everything goes into .venv here: no sudo, and no other
# Python environment on the computer changes. `make start` runs this; without make:
#
#   sh scripts/setup.sh start    set up the panel and the simulated arm if they are not there, and open
#   sh scripts/setup.sh arms     add LeRobot and PyTorch, for real arms
#   sh scripts/setup.sh here     into the active environment instead, which already has LeRobot
#   sh scripts/setup.sh update   get the newest arm-lab
#   sh scripts/setup.sh link     make `armlab` work in every folder
#   sh scripts/setup.sh clean    remove .venv; settings, datasets and models stay
#
# It needs uv (https://docs.astral.sh/uv/) or Python 3.10 to 3.13.
set -eu

PYTHON=3.12
GUIDE=https://github.com/mlihgenel/arm-lab/blob/main/docs/install.md

say() { printf '%s\n' "$*"; }
stop() {
  printf '\nerror: %s\n' "$1" >&2
  shift
  for line in "$@"; do printf '%s\n' "$line" >&2; done
  exit 1
}

check_computer() {
  system="$(uname -s)" machine="$(uname -m)"
  case "$system" in
    Darwin)
      [ "$machine" = arm64 ] || [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] ||
        stop "arm-lab needs a Mac with Apple Silicon."
      major="$(sw_vers -productVersion | cut -d. -f1)"
      [ "$1" = sim ] || [ "$major" -ge 14 ] ||
        stop "LeRobot needs macOS 14 or newer; this is macOS $major." "The simulated arm also runs here: make start"
      ;;
    Linux)
      case "$machine" in x86_64 | aarch64 | arm64) ;; *) stop "This needs a 64-bit system; this one is $machine." ;; esac
      if [ "$1" != sim ] && [ -e "${ARMLAB_TEGRA_FILE:-/etc/nv_tegra_release}" ]; then
        stop "This is a Jetson. Its PyTorch is built for the board and must stay as it is." \
          "Use scripts/safe-install.sh, as described here: $GUIDE#jetson-and-other-edge-devices"
      fi
      ;;
    *) stop "This script is for macOS and Linux. On Windows use start.cmd: $GUIDE#windows" ;;
  esac
}

# Changing the packages of an agent that drives an arm could stop it in the middle of a movement.
check_not_running() {
  [ -x "$1" ] || return 0
  if "$1" status >/dev/null 2>&1; then
    stop "arm-lab is running. Disconnect the arm, run 'armlab stop', and then do this again."
  fi
}

check_space() {
  free="$(df -Pk "$ROOT" | awk '
    # The names of the disk and of its folder can have spaces: count from the percentage.
    NR == 2 { for (i = 4; i <= NF; i++) if ($i ~ /%$/) { print int($(i - 1) / 1048576); exit } }')"
  [ -n "$free" ] || return 0
  [ "$free" -ge "$1" ] || stop "About $1 GB of free space is needed; there are $free GB." "Nothing was installed."
}

has_uv() { uv pip install --help 2>/dev/null | grep -q -- --torch-backend; }

# A Python that arm-lab can use, with what makes an environment. On a Mac not one for Intel.
fits() {
  "$1" - <<'EOP' >/dev/null 2>&1
import importlib.util, platform, sys
ok = (3, 10) <= sys.version_info[:2] <= (3, 13) and importlib.util.find_spec("ensurepip")
sys.exit(not ok or (sys.platform == "darwin" and platform.machine() != "arm64"))
EOP
}

find_python() {
  for BASE in ${ARMLAB_PYTHONS:-python3.12 python3.13 python3.11 python3.10 python3 python}; do
    if command -v "$BASE" >/dev/null 2>&1 && fits "$BASE"; then return; fi
  done
  return 1
}

# .venv/.arm-lab says what was installed, for which pyproject.toml, and in which folder: the commands
# in .venv/bin name the folder, so they stop working when it is moved.
needs() { cksum <"$ROOT/pyproject.toml"; }
read_mark() {
  extras="" built="" place=""
  [ ! -r "$MARK" ] || { read -r extras; read -r built; read -r place; } <"$MARK" || true
}
write_mark() { printf '%s\n%s\n%s\n' "$1" "$2" "$ROOT" >"$MARK"; }
ready() {
  read_mark
  [ "$built" = "$(needs)" ] && [ "$place" = "$ROOT" ] && [ -x "$VENV/bin/armlab" ] && "$VENV/bin/python" -c "" 2>/dev/null
}

make_venv() {
  if [ -e "$VENV" ] && { [ -z "$place" ] || [ "$place" = "$ROOT" ]; } && "$VENV/bin/python" -c "" 2>/dev/null; then
    fits "$VENV/bin/python" || stop "The Python in .venv does not fit arm-lab, which needs 3.10 to 3.13." \
      "Remove it with 'make clean', and do this again."
  elif [ "$with" = uv ]; then
    # A Python of uv's own: an update of the computer's Python cannot break it.
    uv venv --clear --quiet --managed-python --python "$PYTHON" "$VENV" || stop "The environment could not be made."
  else
    "$BASE" -m venv --clear "$VENV" || stop "The environment could not be made."
  fi
}

# Installs arm-lab from this folder into .venv, with these extras.
install() {
  wanted="$1" torch="" need=1 size=""
  check_computer "$wanted"
  check_not_running "$VENV/bin/armlab"
  read_mark
  if [ "$wanted" != sim ]; then
    size="about 400 MB" # measured for Python 3.12 in December 2026
    if [ "$system" = Linux ]; then
      # PyPI's PyTorch for Linux brings about 2.5 GB for NVIDIA cards.
      if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then torch=auto size="about 3.3 GB"
      else torch=cpu size="about 900 MB"; fi
    fi
    # Only the first time: later nearly everything is there already.
    [ "$extras" = "$wanted" ] || case "$torch" in auto) need=12 ;; cpu) need=5 ;; *) need=4 ;; esac
  fi
  check_space "$need"
  if has_uv; then with=uv
  elif find_python; then with=pip
  else
    stop "arm-lab needs uv or Python 3.10 to 3.13, and neither was found." \
      "Install one of them, and do this again:" \
      "  uv      https://docs.astral.sh/uv/  (it also brings Python)" \
      "  Python  https://www.python.org/downloads/  (Ubuntu, Debian: also the package python3-venv)"
  fi
  make_venv
  write_mark "$wanted" unfinished
  if [ "$wanted" = sim ]; then say "Installing the panel and the simulated arm into .venv. This can take a minute or two."
  else say "Installing LeRobot and PyTorch into .venv: $size to download the first time."; fi
  if [ "$with" = uv ]; then
    uv pip install --python "$VENV/bin/python" -e ".[$wanted]" ${torch:+--torch-backend "$torch"}
  else
    "$VENV/bin/python" -m pip --version >/dev/null 2>&1 || "$VENV/bin/python" -m ensurepip >/dev/null 2>&1 || true
    [ "$torch" = cpu ] || torch=""
    export PIP_DISABLE_PIP_VERSION_CHECK=1
    "$VENV/bin/python" -m pip install -e ".[$wanted]" ${torch:+--extra-index-url https://download.pytorch.org/whl/cpu}
  fi || stop "The installation did not finish. Do this again; what was downloaded is kept."
  warm_up
  "$VENV/bin/armlab" --version >/dev/null || stop "arm-lab was installed but does not start: $VENV/bin/armlab"
  write_mark "$wanted" "$(needs)"
}

# macOS checks each new library when it is first loaded, for a minute and a half in all. Better now
# than when the panel should open. Nothing is opened or changed by it, and arm-lab works without it.
warm_up() {
  load="import armlab.agent, armlab.web.app, cv2, mujoco"
  [ "$wanted" = sim ] || load="$load; from armlab.recording import preload_lerobot; preload_lerobot()"
  if [ "$system" = Darwin ]; then say "Preparing the first start. This can take two minutes."
  else say "Preparing the first start ..."; fi
  "$VENV/bin/python" -c "$load" >/dev/null 2>&1 || true
}

start() {
  if ! ready; then
    install "${extras:-sim}"
    say ""
    say "arm-lab is ready, in .venv of this folder. 'make start' opens it again. For all other commands,"
    say "such as 'armlab stop', do this once in every new terminal:"
    say "  source .venv/bin/activate"
    say ""
  fi
  exec "$VENV/bin/armlab" open "$@"
}

arms() {
  if ready && [ "$extras" = lerobot,sim ]; then
    say "LeRobot and PyTorch are already here."
  else
    install lerobot,sim
  fi
  if [ "$(uname -s)" = Linux ] && ! id -nG | tr ' ' '\n' | grep -qxE 'dialout|uucp|root'; then
    say ""
    say "Your user may not use the USB ports of the arms yet. Run this once, then log out and in again:"
    say "  sudo usermod -aG dialout \$USER"
  fi
  say ""
  say "Plug in the arms, open the panel with 'make start', and choose 'Set up your arms'."
}

# Prints the LeRobot version of the active environment if arm-lab can use it.
usable_lerobot() {
  "$1" - <<'EOP' 2>/dev/null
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
EOP
}

here() {
  check_computer here
  active=""
  for folder in "${VIRTUAL_ENV:-}" "${CONDA_PREFIX:-}"; do
    if [ -n "$folder" ] && [ -x "$folder/bin/python" ] && lerobot="$(usable_lerobot "$folder/bin/python")"; then
      active="$folder"
      break
    fi
  done
  [ -n "$active" ] || stop "No active environment with a LeRobot that arm-lab can use (0.7, or 0.4.4 and newer 0.4)." \
    "Activate it first, or let arm-lab have its own: make arms"
  check_not_running "$active/bin/armlab"
  check_space 1
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  trap 'exit 130' INT TERM
  # What is installed stays exactly as it is: a solution must have these versions, or there is none.
  "$active/bin/python" - >"$TMP/keep.txt" <<'EOP'
from importlib.metadata import distributions
seen = {d.metadata["Name"]: d.version for d in distributions() if d.metadata["Name"]}
for name, version in sorted(seen.items()):
    if name.lower().replace("_", "-") != "arm-lab":
        print(f"{name}=={version}")
EOP
  say "Adding arm-lab to $active, which has LeRobot $lerobot ..."
  # The extras may ask for another LeRobot or OpenCV than the ones here; arm-lab itself is light.
  for extras in "[lerobot,sim]" "[sim]" ""; do
    if has_uv; then
      uv pip install --python "$active/bin/python" --constraints "$TMP/keep.txt" -e ".$extras"
    else
      "$active/bin/python" -m pip install --constraint "$TMP/keep.txt" -e ".$extras"
    fi >"$TMP/pip.log" 2>&1 || continue
    [ "$extras" = "[lerobot,sim]" ] ||
      say "Some optional packages do not fit here and were left out. 'armlab doctor' says if something is missing."
    say "Done. No version in this environment changed. Open the panel with: armlab open"
    return
  done
  cat "$TMP/pip.log" >&2
  stop "arm-lab could not be added without changing this environment. Nothing was changed." \
    "Let it have an environment of its own: make arms"
}

update() {
  [ -e "$ROOT/.git" ] || stop "This folder did not come from 'git clone', so git cannot update it."
  check_not_running "$VENV/bin/armlab"
  git -C "$ROOT" pull --ff-only || stop "git could not update this folder and says why above. Nothing was changed."
  # The pull may have changed this file, which the shell reads while it runs: go on with the new one.
  exec sh "$ROOT/scripts/setup.sh" refresh
}

refresh() {
  if ! ready; then
    if [ ! -e "$VENV" ]; then say "Now set it up with 'make start'."; return; fi
    install "${extras:-sim}"
  fi
  say "Up to date: $("$VENV/bin/armlab" --version)"
}

ours() { [ "$(readlink "$LINK" 2>/dev/null)" = "$VENV/bin/armlab" ]; }

link() {
  [ -x "$VENV/bin/armlab" ] || stop "arm-lab is not set up here yet. Do 'make start' first."
  if ! ours; then
    if [ -e "$LINK" ] || [ -L "$LINK" ]; then
      stop "There is another armlab already: $LINK" \
        "If the old installer put it there, 'uv tool uninstall arm-lab' removes it. Nothing was changed."
    fi
    mkdir -p "$HOME/.local/bin"
    ln -s "$VENV/bin/armlab" "$LINK"
  fi
  say "'armlab' now works without activating anything: $LINK"
  case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *)
      say "That folder is not on your PATH yet. Add this line to ~/.zshrc or ~/.bashrc, and open a new terminal:"
      say "  export PATH=\"\$HOME/.local/bin:\$PATH\""
      ;;
  esac
}

clean() {
  check_not_running "$VENV/bin/armlab"
  if ours; then rm -f "$LINK"; fi
  rm -rf "$VENV"
  say "Removed .venv. Your settings, datasets and models are still there:"
  say "  ~/.config/armlab  ~/.local/share/armlab  ~/.local/state/armlab"
}

main() {
  ROOT="$(cd "$(dirname "$0")/.." && pwd)"
  VENV="$ROOT/.venv" MARK="$ROOT/.venv/.arm-lab" LINK="$HOME/.local/bin/armlab"
  cd "$ROOT"
  case "${1:-}" in
    start | arms | here | update | refresh | link | clean) "$@" ;;
    *)
      sed -n '2,13s/^# \{0,1\}//p' "$ROOT/scripts/setup.sh" >&2
      exit 2
      ;;
  esac
}

main "$@"
