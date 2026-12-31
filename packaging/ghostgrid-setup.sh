#!/usr/bin/env bash
# GHOSTGRID setup: builds the private Python 3.12 environment GHOSTGRID runs in.
#   full  PyTorch + CUDA, GeoCLIP, StreetCLIP, EasyOCR, AI detector …   ~8 GB, wants an NVIDIA GPU
#   lite  everything except the AI models (EXIF, forensics, sun/weather, video, cases, OSINT, maps)  ~1.3 GB, any PC
# Usage: setup.sh [--lite | --full] [--pause]
#   With neither flag: keeps the mode you picked before, or picks full if an NVIDIA GPU is present, lite if not.
APP=/opt/ghostgrid
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/ghostgrid"
PAUSE=0; MODE=""
for a in "$@"; do
  case "$a" in
    --pause) PAUSE=1 ;;
    --lite)  MODE=lite ;;
    --full)  MODE=full ;;
  esac
done
C=$'\e[96m'; M=$'\e[95m'; G=$'\e[92m'; R=$'\e[91m'; D=$'\e[2m'; N=$'\e[0m'
finish() { [ $PAUSE = 1 ] && { echo; read -rp "${D}press ENTER to close${N} " _; }; exit "$1"; }

has_nvidia() { command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1 || [ -e /proc/driver/nvidia/version ]; }
[ -z "$MODE" ] && MODE="$(cat "$DATA/mode" 2>/dev/null)"
if [ "$MODE" != lite ] && [ "$MODE" != full ]; then
  if has_nvidia; then MODE=full; else MODE=lite; fi
fi
if [ "$MODE" = full ]; then
  VENV="${GHOSTGRID_VENV:-$DATA/venv}"; LOCK="$APP/requirements.lock"; STAMP="$DATA/env.stamp"
  EXTRA=(--extra-index-url https://download.pytorch.org/whl/cu128 --index-strategy unsafe-best-match)
  WHAT="full install: PyTorch (CUDA 12.8) + AI models, ~8 GB, can take a while"
else
  VENV="${GHOSTGRID_VENV_LITE:-$DATA/venv-lite}"; LOCK="$APP/requirements-lite.lock"; STAMP="$DATA/env-lite.stamp"
  EXTRA=()
  WHAT="lite install: no AI models, ~1.3 GB"
fi

printf '%s\n' "$C" \
' ██████╗ ██╗  ██╗ ██████╗ ███████╗████████╗ ██████╗ ██████╗ ██╗██████╗ ' \
'██╔════╝ ██║  ██║██╔═══██╗██╔════╝╚══██╔══╝██╔════╝ ██╔══██╗██║██╔══██╗' \
'██║  ███╗███████║██║   ██║███████╗   ██║   ██║  ███╗██████╔╝██║██║  ██║' \
'██║   ██║██╔══██║██║   ██║╚════██║   ██║   ██║   ██║██╔══██╗██║██║  ██║' \
'╚██████╔╝██║  ██║╚██████╔╝███████║   ██║   ╚██████╔╝██║  ██║██║██████╔╝' \
' ╚═════╝ ╚═╝  ╚═╝ ╚═════╝ ╚══════╝   ╚═╝    ╚═════╝ ╚═╝  ╚═╝╚═╝╚═════╝ ' "$N"
echo "${M}// setup · ${MODE^^} mode${N}"
echo "${D}${WHAT}${N}"
echo "${D}target: $VENV${N}"
[ "$MODE" = lite ] && echo "${D}(want GeoCLIP / StreetCLIP / sign reading later? run: ghostgrid --setup --full)${N}"
echo

UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
[ -x "$UV" ] || { echo "${R}✗ uv not found (install the 'uv' package)${N}"; finish 1; }
[ -f "$LOCK" ] || { echo "${R}✗ missing $LOCK${N}"; finish 1; }
mkdir -p "$DATA"

if [ ! -x "$VENV/bin/python" ]; then
  echo "${C}[1/2]${N} creating Python 3.12 environment"
  "$UV" venv --python 3.12 "$VENV" || { echo "${R}✗ could not create the environment${N}"; finish 1; }
else
  echo "${C}[1/2]${N} environment exists ${D}($("$VENV/bin/python" -V 2>&1))${N}"
fi

echo "${C}[2/2]${N} installing libraries"
"$UV" pip install --python "$VENV/bin/python" -r "$LOCK" "${EXTRA[@]}" \
   || { echo; echo "${R}✗ library install failed: check your connection and run 'ghostgrid --setup' again${N}"; finish 1; }

sha256sum "$LOCK" | cut -c1-64 > "$STAMP"
echo "$MODE" > "$DATA/mode"
echo; echo "${G}[ OK ] GHOSTGRID is ready (${MODE}).${N}"
[ "$MODE" = full ] && echo "${D}AI model weights download on first scan.${N}"
[ $PAUSE = 1 ] && { echo "${D}starting GHOSTGRID…${N}"; sleep 2; exit 0; }
finish 0
