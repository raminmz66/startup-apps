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
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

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
    if os.path.lexists(hidden):
        restore_entry(hidden)  # left by a failed Undo; the rename would overwrite it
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


def restore_leftovers():
    """A hidden file found at startup comes from a failed Undo or a killed app: bring it back."""
    for hidden in user_folder().glob(f".*.desktop{REMOVED}"):
        with suppress(OSError):  # it stays for the next launch
            restore_entry(hidden)


# Installed apps and the form's checks

class App(NamedTuple):
    id: str
    source: Path
    name: str
    comment: str
    command: str
    program: str
    icon: str


def installed_apps():
    apps = []
    for info in Gio.AppInfo.get_all():
        if info.should_show():
            with suppress(UnicodeError):  # PyGObject cannot pass on a desktop ID that is not UTF-8
                icon = info.get_icon()
                apps.append(App(info.get_id(), Path(info.get_filename()), info.get_name(), info.get_description() or "",
                                info.get_commandline() or "", info.get_executable() or "",
                                icon.to_string() if icon else ""))
    return sorted(apps, key=lambda app: (app.name.casefold(), app.id))


def app_line(app, apps):
    """The text under the name. Apps that share a name show their program instead."""
    if sum(other.name == app.name for other in apps) > 1:
        return app.program
    return app.comment or app.command


def matches(app, query):
    query = query.strip().casefold()
    return any(query in text.casefold() for text in (app.name, app.comment, app.command))


def check_command(command, old):
    """(can save, message) for the command field. old is None for a new custom command."""
    command = command.strip()
    old = None if old is None else old.strip()
    if not command:
        return (True, "") if old == "" else (False, "Enter a command.")
    try:
        program = GLib.shell_parse_argv(command)[1][0]
    except GLib.Error:
        return False, "Check the quotes in this command."
    problem = program_problem(program)
    if problem == "missing":
        hint = "Check the path." if program.startswith("/") else "Use the full path; ~ and $HOME do not work here."
        return True, f"Not found: {program}. {hint}"
    if problem:
        return True, BROKEN
    if command != old and "%" in command.replace("%%", ""):
        return True, "% has a special meaning here. Write %% for a plain %."
    return True, ""


# The windows. Nothing above this line uses GTK widgets.

# libadwaita dims subtitles; without opacity: 1 the warning is hard to read.
CSS = (b".subtitle { opacity: 0.7; } "  # libadwaita's own dimming is too faint to read
       b".broken .subtitle, .form-message { color: mix(@warning_color, @window_fg_color, 0.35); opacity: 1; }")


REPEAT_GAP_MS = 2500  # longer than any key repeat delay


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


def _save_failed(name):
    return f"Could not save {name}.\nCheck that the startup folder can be written."


def _one_line(text):
    return GLib.markup_escape_text(" ".join(text.split()))


def _fill(window, header, body):
    """Put a header and a body into a window that Esc closes; return the body's toast overlay."""
    # Capture: otherwise the search entry, or a toast that is up, takes Esc for itself.
    keys = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.CAPTURE)
    keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("Escape"), Gtk.NamedAction.new("window.close")))
    window.add_controller(keys)
    overlay = Adw.ToastOverlay(child=body, vexpand=True)
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    content.append(header)
    content.append(overlay)
    window.set_content(content)
    window.failure = None  # the failure toast that is up
    return overlay


def _fail(window, text=None):
    """One failure toast at a time: dismiss the last one, then show text if there is any."""
    if window.failure:
        window.failure.dismiss()  # "dismissed" clears it before this returns
    if text:
        # HIGH shows it at once, over an Undo toast.
        window.failure = Adw.Toast(title=GLib.markup_escape_text(text), priority=Adw.ToastPriority.HIGH)
        window.failure.connect("dismissed", lambda _: setattr(window, "failure", None))
        window.overlay.add_toast(window.failure)


def _boxed_list():
    boxed = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    boxed.add_css_class("boxed-list")
    return boxed


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, **properties):
        super().__init__(title="Startup Apps", default_width=480, default_height=560, **properties)
        self.rows = []
        self.removed = None  # (hidden file, name) of the removal that Undo can still take back
        self.toast = None  # its Undo toast
        self.failure = None  # the failure toast that is up
        self.timer = 0
        self.press = None  # event time of a mouse press that no key press has followed
        self.removed_press = 0  # event time of the press that removed the last entry
        click = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)  # on the window: rows are rebuilt
        click.connect("pressed", lambda gesture, *_: setattr(self, "press", gesture.get_current_event_time()))
        self.add_controller(click)
        self.add_window = None  # the open Add window
        self.held = {}  # Enter and Space keys that are down: key code -> time of the last press
        self.guard_keys(self)

        self.undo = Gio.SimpleAction(name="undo", enabled=False)
        self.undo.connect("activate", self._undo)
        self.add_action(self.undo)
        for name, run in (("add", self._show_add), ("open-folder", self._open_folder), ("about", self._about)):
            action = Gio.SimpleAction(name=name)
            action.connect("activate", run)
            self.add_action(action)

        header = Adw.HeaderBar()
        add = Gtk.Button(icon_name="list-add-symbolic", action_name="win.add")
        add.set_tooltip_text("Add app (Ctrl+N)")
        set_label(add, "Add app")
        header.pack_start(add)
        menu = Gio.Menu()
        menu.append("Open Startup Folder", "win.open-folder")
        menu.append("About Startup Apps", "win.about")
        menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu)
        menu_button.set_tooltip_text("Menu")
        set_label(menu_button, "Menu")
        self.guard_keys(menu_button.get_popover())  # its key presses never reach the window
        header.pack_end(menu_button)

        self.add_button = Gtk.Button(label="Add App", action_name="win.add", halign=Gtk.Align.CENTER)
        self.add_button.add_css_class("suggested-action")
        empty = Adw.StatusPage(icon_name="system-run-symbolic", title="No Startup Apps",
                               description="Add apps that should start when you log in.", child=self.add_button)

        self.list = _boxed_list()
        heading = Gtk.Label(label="Start when you log in", xalign=0)
        heading.add_css_class("heading")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=24, margin_bottom=80, margin_start=12, margin_end=12)  # room for a toast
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

    # Keys

    def guard_keys(self, widget):
        """One press does one thing: a held Enter or Space must not go on to the next bin, row or window."""
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key_pressed)
        keys.connect("key-released", lambda _, value, code, state: self.held.pop(code, None))
        widget.add_controller(keys)

    def _key_pressed(self, keys, value, code, state):
        if value not in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            return False
        self.press = None  # what this key does is not a double-click
        now = keys.get_current_event_time()
        # The time limit frees a key whose release went to another application.
        repeated = code in self.held and now - self.held[code] < REPEAT_GAP_MS
        self.held[code] = now
        if value == Gdk.KEY_space and isinstance(keys.get_widget().get_root().get_focus(), Gtk.Text):
            return False  # a held Space still types spaces
        return repeated

    # The list

    def reload(self):
        """Read the folder; rebuild the rows only if the entries differ, so the focus stays put."""
        if self.add_window:
            self.add_window.refresh()  # a file can appear or go without changing the list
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
                            subtitle=_one_line(entry.warning or entry.comment or entry.command),
                            activatable=entry.readable)
        row.entry = entry
        if entry.readable:
            row.set_tooltip_text("Edit")
        row.connect("activated", lambda row: EntryForm(self, row.entry).present())
        if entry.warning:
            row.add_css_class("broken")
            warning = Gtk.Image(icon_name="dialog-warning-symbolic")
            warning.add_css_class("warning")
            row.add_suffix(warning)
        row.add_prefix(icon_image(entry.icon))
        row.switch = None
        if entry.readable:
            row.switch = Gtk.Switch(active=entry.enabled, valign=Gtk.Align.CENTER)
            row.switch.set_tooltip_text("Start when you log in")  # or the row's "Edit" shows over it
            set_label(row.switch, f"Start {entry.name} at login")
            row.switch.connect("state-set", self._switched)
            row.add_suffix(row.switch)
        row.bin = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
        row.bin.add_css_class("flat")
        row.bin.set_tooltip_text("Remove")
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
            _fail(self, _save_failed(entry.name))
            GLib.idle_add(switch.set_active, entry.enabled)
            GLib.idle_add(self.reload)  # the entry may be gone
            return True
        row.entry = entry._replace(enabled=on)  # any other difference on disk still redraws the row
        return False

    # Removal and Undo

    def _remove(self, button):
        # A double-click must not go on to the bin that moves under the pointer. Compare when the two presses
        # were made, not when they are handled: a busy app handles clicks late.
        press, self.press = self.press, None
        if press is not None:  # None: the keyboard or a screen reader asked
            # % 2**32: the event clock wraps around.
            if (press - self.removed_press) % 2**32 < self.get_settings().props.gtk_double_click_time:
                return
            self.removed_press = press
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
            _fail(self, f"Could not remove {entry.name}.")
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
        self.toast.connect("dismissed", lambda _: self.forget_removal())
        self.undo.set_enabled(True)
        # A message still up would keep this toast, and its Undo button, waiting behind it.
        _fail(self)
        self.overlay.add_toast(self.toast)

    def forget_removal(self):
        """Delete the removed file for good. Safe to run twice."""
        if self.removed:
            with suppress(OSError):  # else the entry comes back at the next launch
                self.removed[0].unlink()
        self.removed = self.toast = None
        self.undo.set_enabled(False)

    def _undo(self, *_):
        removed, self.removed = self.removed, None  # from here on nothing deletes the hidden file
        if not removed:
            return
        # Ctrl+Z leaves the toast up. Dismiss it later, and only that one: a new removal may come first.
        GLib.idle_add(self._dismiss_undo, self.toast)
        hidden, name = removed
        try:
            result = restore_entry(hidden)
        except OSError:
            _fail(self, f"Could not restore {name}.")
        else:
            if result == "same":
                _fail(self, f"{name} is already back.")
            elif result == "second":
                _fail(self, f"{name} restored as a second entry.")
        self.reload()

    def _dismiss_undo(self, toast):
        if toast == self.toast:  # else the Undo button or a removal has dismissed it
            toast.dismiss()

    # Add

    def _show_add(self, *_):
        self.add_window = AddWindow(self)
        self.add_window.connect("close-request", lambda _: setattr(self, "add_window", None))
        self.add_window.present()

    # Menu

    def _open_folder(self, *_):
        folder = user_folder()
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError:
            _fail(self, "Could not open the startup folder.")
            return
        Gtk.show_uri(self, Gio.File.new_for_path(str(folder)).get_uri(), Gdk.CURRENT_TIME)

    def _about(self, *_):
        about = Gtk.AboutDialog(application=self.get_application(), transient_for=self, modal=True,
                                program_name="Startup Apps", logo_icon_name=APP_ID,
                                comments="Choose which apps start when you log in.")
        self.guard_keys(about)
        about.present()


class AddWindow(Adw.Window):
    def __init__(self, main):
        super().__init__(title="Add Startup App", application=main.get_application(), transient_for=main,
                         modal=True, default_width=480, default_height=560)
        self.main = main
        main.guard_keys(self)

        self.search = Gtk.SearchEntry(margin_top=12, margin_start=12, margin_end=12)
        self.search.get_delegate().set_placeholder_text("Search installed apps")  # GTK 4.6 has no property for it
        set_label(self.search, "Search installed apps")

        custom = Adw.ActionRow(title="Custom command", subtitle="For a script or an app not in the list",
                               activatable=True)
        custom.add_prefix(Gtk.Image(icon_name="utilities-terminal-symbolic", pixel_size=16,
                                    margin_start=8, margin_end=8))  # centred over the 32 px app icons
        custom.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        custom.connect("activated", lambda _: EntryForm(main, add_window=self).present())
        custom_list = _boxed_list()
        custom_list.append(custom)

        apps = installed_apps()
        self.rows = [self._row(app, apps) for app in apps]
        app_list = _boxed_list()
        for row in self.rows:
            app_list.append(row)
        app_list.set_filter_func(lambda row: matches(row.app, self.search.get_text()))
        nothing = Gtk.Label(label="No apps found. You can add a custom command instead.", wrap=True,
                            justify=Gtk.Justification.CENTER, margin_top=18, margin_bottom=18,
                            margin_start=12, margin_end=12)
        app_list.set_placeholder(nothing)
        self.search.connect("search-changed", lambda _: app_list.invalidate_filter())
        self.search.connect("activate", self._add_only_match)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                      margin_top=16, margin_bottom=24, margin_start=12, margin_end=12)
        box.append(custom_list)
        box.append(app_list)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(Adw.Clamp(child=self.search))
        body.append(Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True,
                                       child=Adw.Clamp(child=box)))
        self.overlay = _fill(self, Adw.HeaderBar(), body)
        self.search.grab_focus()
        self.refresh()

    def _row(self, app, apps):
        row = Adw.ActionRow(title=_one_line(app.name), title_lines=1, subtitle_lines=1,
                            subtitle=_one_line(app_line(app, apps)))
        row.app = app
        row.add_prefix(icon_image(app.icon))
        row.button = Gtk.Button(label="Add", valign=Gtk.Align.CENTER)
        set_label(row.button, f"Add {app.name}")
        row.button.connect("clicked", self._add, row)
        row.add_suffix(row.button)
        return row

    def refresh(self):
        """Mark the apps that already have a file in the startup folder."""
        folder = user_folder()
        for row in self.rows:
            added = os.path.lexists(folder / row.app.id)
            if added != row.button.get_sensitive():
                continue
            if added and self.get_focus() == row.button:
                row.grab_focus()  # a disabled button would drop the focus
            word = "Added" if added else "Add"
            row.button.set_label(word)
            row.button.set_sensitive(not added)
            set_label(row.button, f"{word} {row.app.name}")

    def _add_only_match(self, _):
        found = [row for row in self.rows if matches(row.app, self.search.get_text())]
        if len(found) == 1 and found[0].button.get_sensitive():
            found[0].button.emit("clicked")

    def _add(self, button, row):
        try:
            add_app(row.app.source, row.app.id)
        except ERRORS:
            if not os.path.lexists(user_folder() / row.app.id):  # else it was there already
                _fail(self, _save_failed(row.app.name))
                return
        _fail(self)
        row.grab_focus()
        self.main.reload()  # marks the button too


def _field(title, entry, *below):
    label = Gtk.Label(label=title, xalign=0)
    label.add_css_class("caption")
    set_label(entry, title)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                  margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
    for widget in (label, entry, *below):
        box.append(widget)
    return box


def _caption(text=""):
    # WORD_CHAR: a long path without spaces must not widen the form.
    label = Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
    label.add_css_class("caption")
    no_hyphens = Pango.AttrList()
    no_hyphens.insert(Pango.attr_insert_hyphens_new(False))  # they would look like part of the path
    label.set_attributes(no_hyphens)
    return label


class EntryForm(Adw.Window):
    """Edit an entry, or add a custom command when there is no entry."""

    def __init__(self, main, entry=None, add_window=None):
        super().__init__(title="Edit Startup App" if entry else "Custom Command", application=main.get_application(),
                         transient_for=add_window or main, modal=True, default_width=480)
        self.main, self.entry, self.add_window = main, entry, add_window
        main.guard_keys(self)
        self.touched = set()  # no "Enter a ..." before the user has changed that field

        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        cancel = Gtk.Button(label="Cancel", action_name="window.close")
        header.pack_start(cancel)
        self.save = Gtk.Button(label="Save" if entry else "Add")
        self.save.add_css_class("suggested-action")
        self.save.connect("clicked", self._save)
        header.pack_end(self.save)

        self.name = Gtk.Entry(text=entry.name if entry else "", activates_default=True)
        self.command = Gtk.Entry(text=entry.command if entry else "", activates_default=True)
        self.messages = {field: _caption() for field in (self.name, self.command)}
        for field, message in self.messages.items():
            message.add_css_class("form-message")
            field.connect("changed", self._changed)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.START,
                       margin_top=24, margin_bottom=80, margin_start=12, margin_end=12)  # room for the failure toast
        card.add_css_class("card")
        card.append(_field("Name", self.name, self.messages[self.name]))
        card.append(Gtk.Separator())
        note = _caption('Runs without a shell. For pipes, && or variables, use sh -c "..."')
        card.append(_field("Command", self.command, self.messages[self.command], note))
        self.overlay = _fill(self, header, Adw.Clamp(child=card))
        self.set_default_widget(self.save)
        broken = entry and (entry.warning == BROKEN or entry.warning.startswith("Not found"))
        (self.command if broken else self.name).grab_focus()
        self._check()

    def _changed(self, field):
        self.touched.add(field)
        self._check()

    def _check(self):
        named = bool(self.name.get_text().strip())
        can_save, message = check_command(self.command.get_text(), self.entry.command if self.entry else None)
        if not self.command.get_text().strip() and self.command not in self.touched:
            message = ""
        for field, text in ((self.name, "" if named or self.name not in self.touched else "Enter a name."),
                            (self.command, message)):
            self.messages[field].set_label(text)
            self.messages[field].set_visible(bool(text))
            field.update_property([Gtk.AccessibleProperty.DESCRIPTION], [text])
        self.save.set_sensitive(named and can_save)

    def _save(self, _):
        name, command = self.name.get_text(), self.command.get_text()
        try:
            if self.entry:
                edit_entry(self.entry, name, command)
            else:
                add_custom(name, command)
        except ERRORS as error:
            gone = self.entry and isinstance(error, FileNotFoundError)
            _fail(self, "This entry no longer exists." if gone else _save_failed(name.strip()))
            return
        self.close()
        if self.add_window:
            self.add_window.close()
        self.main.reload()


def main():
    GLib.set_prgname(APP_ID)
    app = Adw.Application(application_id=APP_ID)
    window = None

    def startup(app):
        restore_leftovers()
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
