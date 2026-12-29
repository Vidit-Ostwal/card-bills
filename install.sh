#!/bin/sh
# Card Bills installer. It installs into your home folder only, and never asks for your password.
#   1. gets uv, a tool that installs Python apps, unless you have it
#   2. installs Card Bills with it
#   3. opens the setup page in your browser
set -eu

# Where the published app lives. Empty until the project is on GitHub.
PUBLISHED=""
UV_VERSION="0.13.8"
DATA="$HOME/Library/Application Support/card-bills"

say() { printf '%s\n' "$*"; }
stop() { printf 'Cannot install: %s\n' "$*" >&2; exit 1; }

main() {
    [ "$(uname -s)" = Darwin ] || stop "Card Bills works only on a Mac for now."
    [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = 1 ] || stop "Card Bills needs a Mac with an Apple chip (M1 or later)."
    [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || stop "Card Bills needs macOS 14 or later."
    [ "$(id -u)" != 0 ] || stop "run this without sudo."

    source="${CARD_BILLS_SOURCE:-$PUBLISHED}"
    here=$(cd "$(dirname "$0")" 2>/dev/null && pwd || true)
    if [ -z "$source" ] && [ -f "$here/src/card_bills/setup.py" ]; then
        source="$here"
    fi
    [ -n "$source" ] || stop "no download address is set yet. Run install.sh from the project folder."

    uv=$(command -v uv || true)
    if [ -z "$uv" ]; then
        uv="$DATA/bin/uv"
        if [ ! -x "$uv" ]; then
            say "Getting uv..."
            script=$(curl -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh") || stop "uv could not be downloaded. Check your connection."
            printf '%s' "$script" | env UV_UNMANAGED_INSTALL="$DATA/bin" sh >/dev/null
        fi
    fi

    say "Installing Card Bills..."
    "$uv" tool install --quiet --python 3.13 --reinstall-package card-bills --force "$source"
    app="$("$uv" tool dir --bin)/card-bills"
    [ -x "$app" ] || stop "the app was not found after installing."
    say "Installed."
    if [ "${CARD_BILLS_NO_SETUP:-}" = 1 ]; then
        say "Run this to continue: $app setup"
    else
        exec "$app" setup
    fi
}

main "$@"   # last line, so that a half-downloaded script does nothing
