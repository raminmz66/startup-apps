#!/usr/bin/python3
"""Startup Apps: manage the entries in the user's autostart folder."""

import itertools
import os
import re
import stat
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple

from gi.repository import Gio, GLib

APP_ID = "io.github.raminmz66.StartupApps"
ERRORS = (OSError, GLib.Error)

GROUP = "Desktop Entry"
ENABLED = "X-GNOME-Autostart-enabled"
REMOVED = ".startup-apps-removed"
BROKEN = "Cannot start. Check the command."


class Entry(NamedTuple):
    path: Path
    name: str
    command: str
    comment: str
    icon: str
    enabled: bool
    warning: str
    readable: bool


def user_folder():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart"


def _system_folders():
    data = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    config = os.environ.get("XDG_CONFIG_DIRS") or "/etc/xdg"
    return ([Path(d, "gnome", "autostart") for d in data.split(":") if d]
            + [Path(d, "autostart") for d in config.split(":") if d])


def _load(path):
    key_file = GLib.KeyFile()
    try:
        key_file.load_from_file(str(path), GLib.KeyFileFlags.KEEP_COMMENTS | GLib.KeyFileFlags.KEEP_TRANSLATIONS)
    except (RuntimeError, UnicodeError):  # PyGObject cannot convert an error that quotes non-UTF-8 bytes
        raise GLib.Error(f"Cannot be read: {path}") from None
    if not key_file.has_group(GROUP):
        raise GLib.Error(f"No [{GROUP}] group in {path}")
    return key_file


def _drop(key_file, key):
    # Never list the keys: get_keys() aborts the process on a key name that is not UTF-8.
    with suppress(GLib.Error):
        key_file.remove_key(GROUP, key)


def _text(get, *args):
    try:
        return get(GROUP, *args)
    except GLib.Error:
        return ""


def _flag(key_file, key, absent):
    """An invalid value counts as false, as in gnome-session."""
    try:
        return key_file.get_boolean(GROUP, key)
    except GLib.Error as error:
        return absent if error.code == GLib.KeyFileError.KEY_NOT_FOUND else False


def _file_name(path):
    """The file name as text that GTK accepts, even when its bytes are not UTF-8."""
    return os.fsencode(path.name).decode(errors="replace")


def list_entries():
    entries = [read_entry(path) for path in user_folder().glob("*.desktop") if not path.is_dir()]
    return sorted(entries, key=lambda entry: (entry.name.casefold(), entry.path.name))


def read_entry(path):
    try:
        key_file = _load(path)
    except GLib.Error:
        return Entry(path, _file_name(path), "", "", "", False, "Cannot be read", False)
    name = _text(key_file.get_locale_string, "Name", None).strip() or _file_name(path)
    command = _text(key_file.get_string, "Exec")
    comment = _text(key_file.get_locale_string, "Comment", None)
    enabled = not _flag(key_file, "Hidden", False) and _flag(key_file, ENABLED, True)
    try_exec = _text(key_file.get_string, "TryExec")
    dbus = _flag(key_file, "DBusActivatable", False)

    # Without its command every application entry loads, so a refused one still has an icon and a desktop list.
    for key in ("Exec", "TryExec"):
        _drop(key_file, key)
    key_file.set_string(GROUP, "Type", "Application")
    try:
        info = Gio.DesktopAppInfo.new_from_keyfile(key_file)
    except TypeError:
        info = None
    icon = info.get_icon() if info else None
    if info and not info.get_show_in(None):
        warning = "Does not start on this desktop"
    else:
        warning = _start_problem(path, try_exec, command, dbus)
    return Entry(path, name, command, comment, icon.to_string() if icon else "", enabled, warning, True)


def _start_problem(path, try_exec, command, dbus):
    try:
        Gio.DesktopAppInfo.new_from_filename(str(path))  # the session uses the same loader
    except TypeError:
        try:
            words = GLib.shell_parse_argv(command)[1]
        except GLib.Error:
            words = []
        for program in (try_exec, *words[:1]):
            if program and program_problem(program) == "missing":
                home = str(Path.home()) + "/"
                if program.startswith(home):
                    program = "~/" + program[len(home):]
                return f"Not found: {program}"
        return BROKEN
    return "" if command or dbus else BROKEN


def program_problem(program):
    if GLib.find_program_in_path(program):
        return ""
    return "cannot start" if "/" in program and os.path.exists(program) else "missing"


def has_system_twin(file_name):
    return any((folder / file_name).exists() for folder in _system_folders())


def _turn_on(key_file):
    key_file.set_boolean(GROUP, ENABLED, True)
    _drop(key_file, "Hidden")


def _stop_dbus_activation(key_file):
    """With D-Bus activation on, Exec is ignored."""
    if _flag(key_file, "DBusActivatable", None) is not None:  # present
        key_file.set_boolean(GROUP, "DBusActivatable", False)


def _save(key_file, path):
    """Write by rename, so a link becomes a regular file and its target is left alone."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = path.stat().st_mode if path.is_file() and not path.is_symlink() else None
    try:
        key_file.save_to_file(str(path))
    except UnicodeError:  # PyGObject cannot pass on a file name that is not UTF-8
        raise OSError(f"Cannot save {_file_name(path)}") from None
    if mode is not None:
        path.chmod(stat.S_IMODE(mode))


def set_enabled(path, on):
    key_file = _load(path)
    if on:
        _turn_on(key_file)
    else:
        key_file.set_boolean(GROUP, ENABLED, False)
    _save(key_file, path)


def edit_entry(entry, name, command):
    name, command = name.strip(), command.strip()
    new_name = name != entry.name.strip()
    new_command = command != entry.command.strip()
    if not (new_name or new_command):
        return
    entry.path.stat()  # FileNotFoundError if the entry is gone
    key_file = _load(entry.path)
    if new_name:
        locale = key_file.get_locale_for_key(GROUP, "Name", None)
        if locale:
            key_file.set_locale_string(GROUP, "Name", locale, name)
        else:
            key_file.set_string(GROUP, "Name", name)
    if new_command:
        key_file.set_string(GROUP, "Exec", command)
        _drop(key_file, "TryExec")
        _stop_dbus_activation(key_file)
    _save(key_file, entry.path)


def add_app(source, desktop_id):
    key_file = _load(source)
    _turn_on(key_file)
    _stop_dbus_activation(key_file)
    path = user_folder() / desktop_id
    # ponytail: another program can create the file between this check and the rename; no lock stops that.
    if os.path.lexists(path):
        raise FileExistsError(f"{path} already exists")
    _save(key_file, path)
    return path


def _free_path(stem):
    """The first of stem, stem-2, stem-3... that no user or system entry, not even a broken link, has."""
    folders = [user_folder(), *_system_folders()]
    for number in itertools.count(1):
        name = f"{stem}.desktop" if number == 1 else f"{stem}-{number}.desktop"
        if not any(os.path.lexists(folder / name) for folder in folders):
            return user_folder() / name


def add_custom(name, command):
    name, command = name.strip(), command.strip()
    stem = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:100] or "command"
    key_file = GLib.KeyFile()
    key_file.set_string(GROUP, "Type", "Application")
    key_file.set_string(GROUP, "Name", name)
    key_file.set_string(GROUP, "Exec", command)
    key_file.set_boolean(GROUP, ENABLED, True)
    # ponytail: same check-then-rename gap as in add_app.
    path = _free_path(f"custom-{stem}")
    _save(key_file, path)
    return path


def remove_entry(path):
    hidden = path.with_name(f".{path.name}{REMOVED}")
    path.rename(hidden)
    return hidden


def _same(a, b):
    if a.is_symlink() or b.is_symlink():
        return a.is_symlink() and b.is_symlink() and os.readlink(a) == os.readlink(b)
    return a.is_file() and b.is_file() and a.read_bytes() == b.read_bytes()


def restore_entry(hidden):
    path = hidden.with_name(hidden.name[1:-len(REMOVED)])
    # ponytail: same check-then-rename gap as in add_app.
    if not os.path.lexists(path):
        hidden.rename(path)
        return "restored"
    if _same(hidden, path):
        hidden.unlink()
        return "same"
    hidden.rename(_free_path(path.stem))
    return "second"


def purge(hidden):
    hidden.unlink(missing_ok=True)


def purge_leftovers():
    for hidden in user_folder().glob(f".*.desktop{REMOVED}"):
        purge(hidden)
