#!/usr/bin/python3
"""Startup Apps: manage the entries in the user's autostart folder."""

import itertools
import os
import re
import stat
import sys
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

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
    # ponytail: one remove per save, so a key written twice in one file loses one copy each time.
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
    # ponytail: the hidden name is 22 bytes longer, so file names over 233 bytes cannot be removed.
    hidden = path.with_name(f".{path.name}{REMOVED}")
    path.rename(hidden)
    return hidden


def _same(a, b):
    """False when either cannot be read, so Undo keeps both."""
    try:
        if a.is_symlink() or b.is_symlink():
            return a.is_symlink() and b.is_symlink() and os.readlink(a) == os.readlink(b)
        return a.is_file() and b.is_file() and a.read_bytes() == b.read_bytes()
    except OSError:
        return False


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


# The window. Nothing above this line uses GTK widgets.

# libadwaita dims subtitles; without opacity: 1 the warning is hard to read.
CSS = b".broken .subtitle { color: mix(@warning_color, @window_fg_color, 0.35); opacity: 1; }"


def set_label(widget, text):
    widget.update_property([Gtk.AccessibleProperty.LABEL], [text])


def icon_image(icon):
    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    gicon = None
    with suppress(GLib.Error):
        gicon = Gio.Icon.new_for_string(icon) if icon else None
    if not (isinstance(gicon, Gio.ThemedIcon) and any(theme.has_icon(name) for name in gicon.get_names())
            or isinstance(gicon, Gio.FileIcon) and gicon.get_file().query_exists(None)):
        gicon = Gio.ThemedIcon.new("application-x-executable")
    return Gtk.Image(gicon=gicon, pixel_size=32)


def message_toast(overlay, text):
    # HIGH shows it at once, over an Undo toast.
    toast = Adw.Toast(title=GLib.markup_escape_text(text), priority=Adw.ToastPriority.HIGH)
    overlay.add_toast(toast)
    return toast


def _save_failed(name):
    return f"Could not save {name}.\nCheck that the startup folder can be written."


def _one_line(text):
    return GLib.markup_escape_text(" ".join(text.split()))


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, **properties):
        super().__init__(title="Startup Apps", default_width=480, default_height=560, **properties)
        self.rows = []
        self.removed = None  # (hidden file, name) of the removal that Undo can still take back
        self.toast = None  # its Undo toast
        self.messages = set()  # message toasts that are up or waiting
        self.timer = 0

        self.undo = Gio.SimpleAction(name="undo", enabled=False)
        self.undo.connect("activate", self._undo)
        self.add_action(self.undo)
        for name, run in (("open-folder", self._open_folder), ("about", self._about)):
            action = Gio.SimpleAction(name=name)
            action.connect("activate", run)
            self.add_action(action)

        header = Adw.HeaderBar()
        add = Gtk.Button(icon_name="list-add-symbolic", action_name="win.add")
        set_label(add, "Add app")
        header.pack_start(add)
        menu = Gio.Menu()
        menu.append("Open Startup Folder", "win.open-folder")
        menu.append("About Startup Apps", "win.about")
        menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu)
        set_label(menu_button, "Menu")
        header.pack_end(menu_button)

        self.add_button = Gtk.Button(label="Add App", action_name="win.add", halign=Gtk.Align.CENTER)
        self.add_button.add_css_class("suggested-action")
        empty = Adw.StatusPage(title="No Startup Apps", description="Add apps that should open when you log in.",
                               child=self.add_button)

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("boxed-list")
        heading = Gtk.Label(label="Start when you log in", xalign=0)
        heading.add_css_class("heading")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=24, margin_bottom=24, margin_start=12, margin_end=12)
        box.append(heading)
        box.append(self.list)
        scrolled = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=Adw.Clamp(child=box))

        self.stack = Gtk.Stack(vexpand=True)
        self.stack.add_named(empty, "empty")
        self.stack.add_named(scrolled, "list")
        self.overlay = Adw.ToastOverlay(child=self.stack)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(header)
        content.append(self.overlay)
        self.set_content(content)

        folder = Gio.File.new_for_path(str(user_folder()))
        self.monitor = folder.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self.monitor.connect("changed", self._folder_changed)
        self.reload()

    # The list

    def reload(self):
        """Read the folder; rebuild the rows only if the entries differ, so the focus stays put."""
        entries = list_entries()
        if entries == [row.entry for row in self.rows]:
            return
        focus = self.get_focus()
        focused = next(((row.entry.path, part) for row in self.rows
                        for part, widget in self._parts(row).items() if focus and widget == focus), None)
        for row in self.rows:
            self.list.remove(row)
        self.rows = [self._row(entry) for entry in entries]
        for row in self.rows:
            self.list.append(row)
        self.stack.set_visible_child_name("list" if entries else "empty")
        if focused:
            path, part = focused
            for row in self.rows:
                if row.entry.path == path:
                    (self._parts(row)[part] or row).grab_focus()

    def _parts(self, row):
        return {"row": row, "switch": row.switch, "bin": row.bin}

    def _row(self, entry):
        row = Adw.ActionRow(title=_one_line(entry.name), title_lines=1, subtitle_lines=1,
                            subtitle=_one_line(entry.warning or entry.comment or entry.command))
        row.entry = entry
        if entry.warning:
            row.add_css_class("broken")
            warning = Gtk.Image(icon_name="dialog-warning-symbolic")
            warning.add_css_class("warning")
            row.add_prefix(warning)
        row.add_prefix(icon_image(entry.icon))  # add_prefix puts it in front of the warning
        row.switch = None
        if entry.readable:
            row.switch = Gtk.Switch(active=entry.enabled, valign=Gtk.Align.CENTER)
            set_label(row.switch, f"Start {entry.name} at login")
            row.switch.connect("state-set", self._switched)
            row.add_suffix(row.switch)
        row.bin = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
        row.bin.add_css_class("flat")
        set_label(row.bin, f"Remove {entry.name}")
        row.bin.connect("clicked", self._remove)
        row.add_suffix(row.bin)
        return row

    def _folder_changed(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(200, self._folder_settled)

    def _folder_settled(self):
        self.timer = 0
        self.reload()
        return GLib.SOURCE_REMOVE

    # On and off

    def _switched(self, switch, on):
        row = switch.get_ancestor(Adw.ActionRow)
        entry = row.entry
        if on == entry.enabled:
            return False
        try:
            set_enabled(entry.path, on)
        except ERRORS:
            self._say(_save_failed(entry.name))
            GLib.idle_add(switch.set_active, entry.enabled)
            GLib.idle_add(self.reload)  # the entry may be gone
            return True
        row.entry = read_entry(entry.path)
        return False

    def _say(self, text):
        toast = message_toast(self.overlay, text)
        toast.connect("dismissed", self.messages.discard)
        self.messages.add(toast)

    # Removal and Undo

    def _remove(self, button):
        row = button.get_ancestor(Adw.ActionRow)
        entry, index = row.entry, self.rows.index(row)
        # The last removal is finished first: a second one of the same file reuses its hidden name.
        toast = self.toast
        self.forget_removal()
        if toast:
            toast.dismiss()
        try:
            hidden = remove_entry(entry.path)
        except OSError:
            self._say(f"Could not remove {entry.name}.")
            self.reload()
            return
        self.removed = hidden, entry.name
        self.reload()
        if self.rows:
            self.rows[min(index, len(self.rows) - 1)].bin.grab_focus()
        else:
            self.add_button.grab_focus()
        if has_system_twin(entry.path.name):
            text = f"{entry.name} removed.\nThe system entry with the\nsame name is used again."
        else:
            text = f"{entry.name} removed"
        self.toast = Adw.Toast(title=GLib.markup_escape_text(text), button_label="Undo",
                               action_name="win.undo", timeout=10)
        self.toast.connect("dismissed", self._toast_dismissed)
        self.undo.set_enabled(True)
        # A message still up would keep this toast, and its Undo button, waiting behind it.
        for message in list(self.messages):
            message.dismiss()
        self.overlay.add_toast(self.toast)

    def forget_removal(self):
        """Delete the removed file for good. Safe to run twice."""
        if self.removed:
            with suppress(OSError):  # purge_leftovers tries again at the next launch
                purge(self.removed[0])
        self.removed = self.toast = None
        self.undo.set_enabled(False)

    def _toast_dismissed(self, toast):
        if toast == self.toast:
            self.forget_removal()

    def _undo(self, *_):
        removed, self.removed = self.removed, None  # from here on nothing deletes the hidden file
        if removed:
            GLib.idle_add(self._restore, *removed)

    def _restore(self, hidden, name):
        if self.toast:  # Ctrl+Z; the Undo button has dismissed it already
            self.toast.dismiss()
        try:
            result = restore_entry(hidden)
        except OSError:
            self._say(f"Could not restore {name}.")
        else:
            if result == "same":
                self._say(f"{name} is already back.")
            elif result == "second":
                self._say(f"{name} restored as a second entry.")
        self.reload()
        return GLib.SOURCE_REMOVE

    # Menu

    def _open_folder(self, *_):
        folder = user_folder()
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        Gtk.show_uri(self, Gio.File.new_for_path(str(folder)).get_uri(), Gdk.CURRENT_TIME)

    def _about(self, *_):
        Gtk.AboutDialog(transient_for=self, modal=True, program_name="Startup Apps", logo_icon_name=APP_ID,
                        comments="Choose which apps start when you log in.").present()


def main():
    GLib.set_prgname(APP_ID)
    app = Adw.Application(application_id=APP_ID)
    window = None

    def startup(app):
        with suppress(OSError):
            purge_leftovers()
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        for action, keys in (("win.add", ["<Control>n"]), ("win.undo", ["<Control>z"]),
                             ("window.close", ["<Control>w", "<Control>q"])):
            app.set_accels_for_action(action, keys)

    def activate(app):
        nonlocal window
        window = window or MainWindow(application=app)
        window.present()

    def shutdown(app):
        if window:
            window.forget_removal()

    app.connect("startup", startup)
    app.connect("activate", activate)
    app.connect("shutdown", shutdown)
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
