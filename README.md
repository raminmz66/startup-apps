# Startup Apps

A small GTK 4 app for Ubuntu that manages the apps that start when you log in. It was built for Ubuntu 22.04 with GNOME 42.

With it you can:

- turn an entry on or off
- add an installed app from a searchable list, or type a custom command
- click an entry to change its name or command
- remove an entry, and undo that for 10 seconds
- see which entries will not start, and why

It works on the entries in your startup folder, `~/.config/autostart`. It does not show system entries in `/etc/xdg/autostart`, systemd units or cron jobs. If an entry is a link and you edit it or turn it on or off, the link becomes a local copy and the file it pointed to stays as it was.

Keys: Ctrl+N adds an app, Ctrl+Z undoes a removal, Esc closes the add and edit windows, and Ctrl+W or Ctrl+Q closes the current window.

## Install

```bash
git clone https://github.com/raminmz66/startup-apps.git
cd startup-apps
./install.sh
```

This installs for your user only, without sudo, into `~/.local`. Then open "Startup Apps" from the app menu. The app does not add itself to your startup entries. Run the same command again to update it.

If GTK 4 or libadwaita is missing, the installer stops and asks you to run:

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1
```

## Uninstall

```bash
./install.sh --uninstall
```

Your startup entries stay as they are.

## Tests

```bash
python3 -m pytest
```

You need pytest and `desktop-file-validate`. The tests work in temporary folders and need no display.

## Trying the app safely

To run it on a temporary folder, so your real entries are not touched:

```bash
dbus-run-session -- env XDG_CONFIG_HOME="$(mktemp -d)" ./startup_apps.py
```

Keep `dbus-run-session`. Only one copy of the app runs at a time, so without it you may just bring up a copy that is already open on your real folder.

## License

MIT, see [LICENSE](LICENSE).
