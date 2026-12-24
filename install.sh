#!/usr/bin/env bash
# ./install.sh installs for this user only, without sudo. ./install.sh --uninstall removes it.
set -euo pipefail

case "$*" in
    "" | --uninstall) ;;
    *) echo "Usage: $0 [--uninstall]" >&2; exit 2 ;;
esac

# From the source folder, so a gi.py in the caller's folder is not imported by the check.
cd "$(dirname "$(readlink -f "$0")")"

id=io.github.raminmz66.StartupApps
bin=$HOME/.local/bin/startup-apps
icons=$HOME/.local/share/icons/hicolor
icon=$icons/scalable/apps/$id.svg
entry=$HOME/.local/share/applications/$id.desktop

if [ "$*" = --uninstall ]; then
    rm -f "$bin" "$icon" "$entry"
    done_message="Startup Apps is removed. Your startup entries are unchanged."
else
    if ! /usr/bin/python3 -c 'import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk' >/dev/null 2>&1; then
        echo "GTK 4 or libadwaita for Python is missing. To install what is missing, run this, then run ./install.sh again:" >&2
        echo "  sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1" >&2
        exit 1
    fi
    install -Dm755 startup_apps.py "$bin"
    install -Dm644 "$id.svg" "$icon"
    mkdir -p "$(dirname "$entry")"
    # ponytail: the quotes cover spaces; a home folder with " ` $ \ or % would need Exec escaping.
    { grep -v '^Exec=' "$id.desktop"; printf 'Exec="%s"\n' "$bin"; } >"$entry"
    done_message="Startup Apps is installed. Find it in the app menu."
fi

# A cache that is already there can hide a new icon. Never create one.
if [ -f "$icons/icon-theme.cache" ]; then
    gtk-update-icon-cache -qft "$icons" || true
fi
echo "$done_message"
