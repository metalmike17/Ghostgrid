#!/usr/bin/env bash
# Remove a GHOSTGRID installed by packaging/install.sh (not the pacman package —
# for that use: sudo pacman -R ghostgrid).
#
#   sudo packaging/uninstall.sh              remove the app
#   sudo packaging/uninstall.sh --purge      also delete your data + AI env in $HOME
set -euo pipefail
PKG=ghostgrid
PURGE=0; [ "${1:-}" = "--purge" ] && PURGE=1
[ "$(id -u)" -eq 0 ] || { echo "run with sudo:  sudo $0" >&2; exit 1; }
REAL_USER="${SUDO_USER:-$(id -un)}"
REAL_HOME="$(getent passwd "$REAL_USER" | cut -d: -f6)"; REAL_HOME="${REAL_HOME:-$HOME}"

rm -rf "/opt/$PKG"
rm -f  "/usr/bin/$PKG" \
       "/usr/share/applications/$PKG.desktop" \
       "/usr/share/icons/hicolor/scalable/apps/$PKG.svg"
for s in 16 32 48 64 128 256 512; do
  rm -f "/usr/share/icons/hicolor/${s}x${s}/apps/$PKG.png"
done
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q /usr/share/icons/hicolor || true
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true
echo ":: GHOSTGRID removed."

if [ "$PURGE" = 1 ]; then
  for d in "$REAL_HOME/.local/share/$PKG" "$REAL_HOME/.config/$PKG" \
           "$REAL_HOME/.cache/$PKG" "$REAL_HOME/.local/state/$PKG" "$REAL_HOME/GHOSTGRID"; do
    rm -rf "$d"
  done
  echo ":: Removed your GHOSTGRID data and AI environment."
else
  echo ":: Your data and AI environment in \$HOME were kept. Use --purge to delete them too."
fi
