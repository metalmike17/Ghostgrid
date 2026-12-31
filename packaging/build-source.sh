#!/usr/bin/env bash
# Packs the app (this repo, minus packaging/ and git files) into the source tarball and refreshes checksums.
# Usage: packaging/build-source.sh && cd packaging && makepkg -si
set -e
cd "$(dirname "$0")"
REPO="$(cd .. && pwd)"
ver=$(sed -n 's/^pkgver=//p' PKGBUILD)
rm -f ghostgrid-*.tar.gz
# Only ship what git tracks: personal data (OSINT results), local add-ons and other untracked files stay out.
untracked=$(git -C "$REPO" ls-files --others --directory | sed 's,/$,,')
ex=(); while IFS= read -r f; do [ -n "$f" ] && ex+=(--exclude="./$f"); done <<<"$untracked"
tar --exclude='__pycache__' --exclude='*.pyc' --exclude='./packaging' --exclude='./docs' --exclude='./tests' --exclude='./lab' --exclude='./.git*' \
    "${ex[@]}" \
    --transform "s,^\.,ghostgrid-$ver," -C "$REPO" -czf "ghostgrid-$ver.tar.gz" .
updpkgsums >/dev/null 2>&1 || true
echo "source ready: ghostgrid-$ver.tar.gz ($(du -h ghostgrid-$ver.tar.gz | cut -f1))"
