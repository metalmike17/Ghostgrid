#!/usr/bin/env bash
# GHOSTGRID launcher (installed as /usr/bin/ghostgrid)
#   ghostgrid                 native app window
#   ghostgrid --browser       run in your web browser instead
#   ghostgrid --setup [--lite|--full]   (re)build the environment; lite = no AI models, runs on any PC
APP=/opt/ghostgrid
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/ghostgrid"

case "${1:-}" in
  -h|--help)
    sed -n '2,5p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  --setup)
    shift; exec bash "$APP/setup.sh" "$@" ;;
esac

# which environment: the mode picked at setup (full = AI models, lite = without)
MODE="$(cat "$DATA/mode" 2>/dev/null)"
if [ "$MODE" = lite ]; then
  VENV="${GHOSTGRID_VENV_LITE:-$DATA/venv-lite}"; LOCK="$APP/requirements-lite.lock"; STAMP="$DATA/env-lite.stamp"
else
  VENV="${GHOSTGRID_VENV:-$DATA/venv}"; LOCK="$APP/requirements.lock"; STAMP="$DATA/env.stamp"
fi
WANT="$(sha256sum "$LOCK" | cut -c1-64)"

# first run, or the package was upgraded with new libraries → run setup (in a terminal window if launched from the menu)
if [ ! -x "$VENV/bin/python" ] || [ "$(cat "$STAMP" 2>/dev/null)" != "$WANT" ]; then
  if [ -t 0 ] && [ -t 1 ]; then
    bash "$APP/setup.sh" || exit 1
  else
    cmd=(bash "$APP/setup.sh" --pause)
    for t in konsole gnome-terminal kitty alacritty foot wezterm xfce4-terminal xterm; do
      command -v "$t" >/dev/null || continue
      case $t in
        konsole)        konsole --hide-menubar -p tabtitle=GHOSTGRID -e "${cmd[@]}" ;;
        gnome-terminal) gnome-terminal --wait -- "${cmd[@]}" ;;
        wezterm)        wezterm start -- "${cmd[@]}" ;;
        *)              "$t" -e "${cmd[@]}" ;;
      esac
      break
    done
  fi
  # setup may have picked a mode (first run): re-read it and check the environment it built
  MODE="$(cat "$DATA/mode" 2>/dev/null)"
  if [ "$MODE" = lite ]; then
    VENV="${GHOSTGRID_VENV_LITE:-$DATA/venv-lite}"; LOCK="$APP/requirements-lite.lock"; STAMP="$DATA/env-lite.stamp"
  else
    VENV="${GHOSTGRID_VENV:-$DATA/venv}"; LOCK="$APP/requirements.lock"; STAMP="$DATA/env.stamp"
  fi
  [ "$(cat "$STAMP" 2>/dev/null)" = "$(sha256sum "$LOCK" | cut -c1-64)" ] || {
    notify-send -a GHOSTGRID -i ghostgrid "GHOSTGRID setup did not finish" "Run 'ghostgrid --setup' in a terminal to see what went wrong." 2>/dev/null
    exit 1; }
fi

# local vision LLM (optional)
if ! curl -s -m 1 -o /dev/null http://127.0.0.1:11434/api/tags; then
  OLLAMA="$(command -v ollama || true)"; [ -z "$OLLAMA" ] && [ -x "$HOME/.local/bin/ollama" ] && OLLAMA="$HOME/.local/bin/ollama"
  if [ -n "$OLLAMA" ]; then
    mkdir -p "$HOME/.local/state/ghostgrid"
    nohup "$OLLAMA" serve >> "$HOME/.local/state/ghostgrid/ollama.log" 2>&1 &
  fi
fi

export PYTHONDONTWRITEBYTECODE=1
if [ "${1:-}" = "--browser" ]; then
  shift; exec "$VENV/bin/python" "$APP/server.py" "$@"
fi
exec "$VENV/bin/python" "$APP/desktop.py" "$@"
