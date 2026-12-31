#!/usr/bin/env bash
# GHOSTGRID universal installer — works on Debian/Ubuntu/Mint/Pop, Fedora/RHEL,
# Arch/CachyOS/EndeavourOS/Manjaro and openSUSE. For Arch you can also use the
# pacman package; this script is the portable path for every other distro.
#
#   sudo packaging/install.sh            install (or upgrade) GHOSTGRID
#   sudo packaging/install.sh --dry-run  show what it would do, change nothing
#
# It installs a few small system tools, then copies the app to /opt/ghostgrid.
# The ~8 GB AI environment is built by `uv` on first launch, the same on every
# distro, so nothing heavy is installed here.
set -euo pipefail

PKG=ghostgrid
DEST=/opt/$PKG
HERE="$(cd "$(dirname "$(realpath "$0")")" && pwd)"   # packaging/
ROOT="$(dirname "$HERE")"                              # repo / source root
DRY=0; [ "${1:-}" = "--dry-run" ] && DRY=1

C=$'\e[96m'; G=$'\e[92m'; Y=$'\e[93m'; R=$'\e[91m'; D=$'\e[2m'; N=$'\e[0m'
say()  { printf '%s\n' "${C}::${N} $*"; }
warn() { printf '%s\n' "${Y}!!${N} $*"; }
die()  { printf '%s\n' "${R}✗${N} $*" >&2; exit 1; }
run()  { if [ "$DRY" = 1 ]; then printf '%s\n' "${D}would run:${N} $*"; else eval "$*"; fi; }

# ---- must be root (except for a dry run) ----------------------------------
if [ "$DRY" = 0 ] && [ "$(id -u)" -ne 0 ]; then
  die "run with sudo:  sudo $0"
fi
# the human to build the per-user AI env as (not root)
REAL_USER="${SUDO_USER:-$(id -un)}"
REAL_HOME="$(getent passwd "$REAL_USER" | cut -d: -f6)"; REAL_HOME="${REAL_HOME:-$HOME}"

[ -f "$ROOT/server.py" ] || die "can't find the app files next to this script ($ROOT)"

# ---- detect the distro family --------------------------------------------
. /etc/os-release 2>/dev/null || true
ID_ALL=" ${ID:-} ${ID_LIKE:-} "
family=""
case "$ID_ALL" in
  *" debian "*|*" ubuntu "*) family=debian ;;
  *" fedora "*|*" rhel "*|*" centos "*) family=fedora ;;
  *" arch "*) family=arch ;;
  *" suse "*|*" opensuse "*) family=suse ;;
esac
[ -n "$family" ] && say "detected ${G}${PRETTY_NAME:-$ID}${N} (${family} family)" \
                 || warn "unknown distro (${PRETTY_NAME:-$ID}); will try best-effort and skip missing package managers"

# ---- install the handful of system tools ---------------------------------
# exiftool, ffmpeg (ffprobe), notify-send (libnotify), xdg-open (xdg-utils), curl
case "$family" in
  debian) run "apt-get update -qq"
          run "apt-get install -y libimage-exiftool-perl ffmpeg libnotify-bin xdg-utils curl" ;;
  fedora) run "dnf install -y perl-Image-ExifTool ffmpeg-free libnotify xdg-utils curl" ;;
  arch)   run "pacman -Sy --needed --noconfirm perl-image-exiftool ffmpeg libnotify xdg-utils curl uv hicolor-icon-theme" ;;
  suse)   run "zypper --non-interactive install exiftool ffmpeg libnotify-tools xdg-utils curl" ;;
  *)      warn "install these yourself: exiftool, ffmpeg, libnotify (notify-send), xdg-utils, curl" ;;
esac

# ---- uv (builds the Python env on first run); not needed if a distro shipped it
if [ "$DRY" = 1 ]; then
  printf '%s\n' "${D}would ensure 'uv' is installed for ${REAL_USER} (via https://astral.sh/uv if missing)${N}"
elif command -v uv >/dev/null 2>&1 || [ -x "$REAL_HOME/.local/bin/uv" ]; then
  say "uv already present"
else
  say "installing uv for ${REAL_USER}"
  sudo -u "$REAL_USER" sh -c 'curl -LsSf https://astral.sh/uv/install.sh | sh' \
    || die "uv install failed — install 'uv' from your package manager, then re-run"
fi

# ---- copy the app to /opt/ghostgrid (same file set the tarball ships) -----
say "installing app to ${DEST}"
run "rm -rf '$DEST'"
run "install -d '$DEST'"
# portable copy with the same exclusions as build-source.sh
run "tar -C '$ROOT' --exclude=__pycache__ --exclude='*.pyc' --exclude=./packaging \
     --exclude=./docs --exclude=./tests --exclude=./lab --exclude='./.git*' \
     -cf - . | tar -C '$DEST' -xf -"
run "find '$DEST' -type d -exec chmod 755 {} +"
run "find '$DEST' -type f -exec chmod 644 {} +"

# ---- launcher, setup, desktop entry, icons -------------------------------
run "install -Dm755 '$HERE/ghostgrid-setup.sh' '$DEST/setup.sh'"
run "install -Dm755 '$HERE/ghostgrid.sh'       '/usr/bin/$PKG'"
run "install -Dm644 '$HERE/ghostgrid.desktop'  '/usr/share/applications/$PKG.desktop'"
run "install -Dm644 '$ROOT/assets/ghostgrid.svg' '/usr/share/icons/hicolor/scalable/apps/$PKG.svg'"
for s in 16 32 48 64 128 256 512; do
  run "install -Dm644 '$ROOT/assets/ghostgrid-$s.png' '/usr/share/icons/hicolor/${s}x${s}/apps/$PKG.png'"
done
run "command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q /usr/share/icons/hicolor || true"
run "command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true"

printf '\n%s\n' "${G}[ OK ]${N} GHOSTGRID installed."
printf '%s\n' "   Launch it from your app menu or run ${C}ghostgrid${N}."
printf '%s\n' "   ${D}First launch builds the AI engine in ~/.local/share/ghostgrid (one-time, ~8 GB).${N}"
printf '%s\n' "   ${D}Optional vision LLM: install Ollama (https://ollama.com) then: ollama pull qwen2.5vl:7b${N}"
[ "$DRY" = 1 ] && printf '%s\n' "${Y}(dry run — nothing was changed)${N}"
