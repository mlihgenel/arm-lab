#!/usr/bin/env bash
# Install arm-lab into an EXISTING Python environment without letting pip move packages that
# were built for the device (PyTorch, OpenCV, numpy on a Jetson, for example).
#
#   bash scripts/safe-install.sh [-c CONSTRAINTS] [--pull] [--extras EXTRAS]
#
#   -c FILE        pip constraints file (example: examples/constraints/jetson-orin.txt)
#   --pull         git pull --ff-only first
#   --extras LIST  install extras too, e.g. --extras dev
#   PROTECT        packages that must not change
#                  (default: "numpy torch torchvision pydantic opencv")
#
# Activate the environment first (conda activate ..., source venv/bin/activate). Steps: a pip
# dry run; stop if a protected package would be installed, upgraded or removed; install in
# editable mode; stop if `pip check` shows NEW conflicts; confirm protected versions are unchanged.
set -euo pipefail

cd "$(dirname "$0")/.."
CONSTRAINTS=()
PULL=0
TARGET="."
while (($#)); do
  case "$1" in
    -c) CONSTRAINTS=(-c "$2"); shift 2 ;;
    --pull) PULL=1; shift ;;
    --extras) TARGET=".[$2]"; shift 2 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
read -r -a PROTECT <<<"${PROTECT:-numpy torch torchvision pydantic opencv}"
PY="${PYTHON:-python}"

echo "==> Python: $("$PY" -c 'import sys; print(sys.executable)')"
if ((PULL)); then
  echo "==> git pull --ff-only"
  git pull --ff-only
fi

versions() {
  "$PY" - "${PROTECT[@]}" <<'EOF'
import sys
from importlib import metadata
names = {d.metadata["Name"].lower(): d.version for d in metadata.distributions() if d.metadata["Name"]}
for want in sys.argv[1:]:
    hits = sorted(f"{n}=={v}" for n, v in names.items() if n == want or n.startswith(want + "-"))
    print(" ".join(hits) or f"{want}==(not installed)")
EOF
}

BEFORE="$(versions)"
echo "==> Protected packages"
echo "$BEFORE"
# Environments often have conflicts already; only NEW ones stop the install.
CHECK_BEFORE="$("$PY" -m pip check 2>&1 | sort || true)"

echo "==> pip dry run"
DRY="$("$PY" -m pip install --dry-run -e "$TARGET" ${CONSTRAINTS[@]+"${CONSTRAINTS[@]}"} 2>&1)" || {
  echo "$DRY" >&2
  echo "error: pip dry run failed" >&2
  exit 1
}
echo "$DRY" | grep -E '^Would ' || echo "(nothing to install)"

PATTERN="^($(IFS='|'; echo "${PROTECT[*]}"))([-_][a-z_-]*)?$"
BAD=()
while IFS= read -r line; do
  case "$line" in
    "Would install "*)
      for item in ${line#Would install }; do
        name="$(printf '%s' "${item%-*}" | tr '[:upper:]_' '[:lower:]-')"
        [[ "$name" =~ $PATTERN ]] && BAD+=("$item")
      done
      ;;
    *[Uu]ninstall*|*[Uu]pgrad*)
      lower="$(printf '%s' "$line" | tr '[:upper:]' '[:lower:]')"
      for p in "${PROTECT[@]}"; do
        [[ "$lower" == *"$p"* ]] && BAD+=("$line")
      done
      ;;
  esac
done <<<"$DRY"
if ((${#BAD[@]} > 0)); then
  echo "STOPPED: pip would change protected packages (nothing was installed):" >&2
  printf '  - %s\n' "${BAD[@]}" >&2
  echo "Pin their current versions in a constraints file and pass it with -c." >&2
  exit 1
fi

echo "==> pip install -e $TARGET"
"$PY" -m pip install -e "$TARGET" ${CONSTRAINTS[@]+"${CONSTRAINTS[@]}"}

CHECK_AFTER="$("$PY" -m pip check 2>&1 | sort || true)"
NEW="$(comm -13 <(echo "$CHECK_BEFORE") <(echo "$CHECK_AFTER") | grep -v '^No broken' || true)"
if [[ -n "$NEW" ]]; then
  echo "STOPPED: the install added dependency conflicts:" >&2
  echo "$NEW" >&2
  exit 1
fi

AFTER="$(versions)"
if [[ "$BEFORE" != "$AFTER" ]]; then
  echo "error: protected packages changed:" >&2
  diff <(echo "$BEFORE") <(echo "$AFTER") >&2 || true
  exit 1
fi
echo "==> Done. Protected packages unchanged. Next: armlab doctor"
