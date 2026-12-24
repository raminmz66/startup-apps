# Startup Apps: design

Date: 2026-12-24. Status: ready to plan. Ramin approved the scope and layout A; nothing here needs a new decision from him.

## Intent

Ramin wants "a small app which allows me to manage startup apps on my ubuntu, so I could add/remove them via a proper ui". The machine already has Ubuntu's Startup Applications (`gnome-session-properties`). He chose to build a new app because the stock one makes you type commands by hand and looks dated.

Target: Ubuntu 22.04.5, GNOME 42, X11.

Goals:

- See your startup apps, and turn each one on or off.
- Add an installed app by picking it from a list.
- Add a script or any other command by hand.
- Edit and remove entries, with Undo for a removal.
- Show when an entry cannot start.

Non-goals: system entries in `/etc/xdg/autostart`, systemd units, cron, start delay, startup impact, settings, translations.

Anti-goals: a bigger startup manager; losing or damaging an entry; a warning on an entry that works.

## Who decided what

Ramin decided:

- A small app.
- Layout A: one list with a switch and a bin per row, an Add window with search and "Custom command", an Edit window for name and command, Undo after a removal, an empty state and a warning on broken entries.
- Ubuntu's standard look. No PRODUCT.md or DESIGN.md.

Everything else here is Claude's call and open to change. The calls you would notice while using the app are marked **(call)**.

## Approaches

| Approach | For | Against |
|---|---|---|
| Python 3, GTK 4, libadwaita (chosen, call) | Native look, already on the machine, no build step | libadwaita 1.1.7 lacks some newer widgets |
| Python 3, GTK 3, like docker-janitor | Known pattern | Looks dated, which is a reason for this project |
| Tauri | Free choice of look | A Rust and web toolchain for one list |

## Constraints

- Only the distribution's `python3-gi`, `gir1.2-gtk-4.0` and `gir1.2-adw-1`. No pip packages.
- GTK 4.6.9 and libadwaita 1.1.7. Do not use AdwEntryRow, AdwSwitchRow, AdwMessageDialog, AdwAboutWindow, AdwBanner, AdwToolbarView, AdwDialog, GtkFileDialog or GtkAlertDialog. They are absent.
- Rows and toasts read their text as markup. Escape every name, comment, command and path with `GLib.markup_escape_text`.

## Files

| File | Purpose |
|---|---|
| `startup_apps.py` | The whole app. Entry functions first, without GTK; windows below |
| `test_startup_apps.py` | pytest tests for the entry functions |
| `io.github.raminmz66.StartupApps.desktop` | App menu entry |
| `io.github.raminmz66.StartupApps.svg` | Icon |
| `install.sh` | Installs; `install.sh --uninstall` removes |
| `README.md` | What it does, install, uninstall, how to test safely |

`install.sh` checks that GTK 4 and libadwaita load, and prints the `apt` command if they do not. It copies the module to `~/.local/bin/startup-apps`, the icon to `~/.local/share/icons/hicolor/scalable/apps/`, and the menu entry to `~/.local/share/applications/` with the full path in `Exec`. It never uses sudo and never adds the app to startup. Uninstall removes those three files and leaves startup entries alone.

The module starts with `#!/usr/bin/python3`, because another Python on `PATH` may lack `gi`. Call `GLib.set_prgname()` with the app ID before creating the app. Without it, X11 reports the window class as `python3` and the dock cannot match the icon. Set `StartupWMClass` to the app ID as well.

## Main window

Title "Startup Apps", about 480 by 560, resizable. Header bar: + on the left ("Add app"), menu on the right. Tooltips: "Add app (Ctrl+N)", "Menu", "Remove" on the bin, "Start when you log in" on the switch, "Edit" on a readable row.

Under the heading "Start when you log in" is a list sorted by name, ignoring case. Turning an entry off does not move it. Each row has:

- The icon. If it is missing, the generic `application-x-executable` icon.
- The name, in the user's language when the file has it. If there is no readable name, the file name.
- One line below: the comment, or the command when there is no comment. A warning replaces it.
- A warning icon if there is a warning, then a switch, then a bin button.

The list leaves room below it, so a toast does not hide the last row for good.

Clicking the row opens Edit. The list shows every `*.desktop` file in the user's folder, including `NoDisplay=true` entries, because the session starts those too.

Menu **(call)**: "Open Startup Folder" (creates the folder if needed) and "About Startup Apps".

## Add window

A separate window over the main one, titled "Add Startup App", with the cursor in the search field.

1. Search field, "Search installed apps". It matches the name, comment and command, ignoring case. Enter adds the app when exactly one row matches and it is not added yet.
2. "Custom command" row, "For a script or an app not in the list". It stays visible whatever the search finds, and opens the form.
3. Installed apps sorted by name: every `Gio.AppInfo.get_all()` item whose `should_show()` is true. Each has an Add button.

The line under each app is its comment, or its command if it has none. When two visible apps share a name, both show the program path. On this machine the two Firefox entries become `/home/ramin/opt/firefox/firefox` and `/snap/bin/firefox`.

Pressing Add saves the entry, turned on. The button becomes a disabled "Added", and the window stays open so more can be added **(call)**. An app also shows "Added" when a file with its desktop ID is already in the user's folder, even if that entry is off or is a broken link.

If nothing matches: "No apps found. You can add a custom command instead."

## Edit and custom command form

One window, two uses:

| | Edit | Custom command |
|---|---|---|
| Title | Edit Startup App | Custom Command |
| Buttons | Cancel, Save | Cancel, Add |
| Fields | Filled from the entry | Empty |
| After saving | Closes | Closes, and closes the Add window |

The fields are Name and Command. The cursor starts in Name, or in Command when the entry's warning is "Not found: ..." or "Cannot start. Check the command.". A fixed note under Command says: "Runs without a shell. For pipes, && or variables, use sh -c "..."".

Checks, run as you type:

| Case | Result |
|---|---|
| Name empty after trimming | Save disabled |
| Command empty, in a new custom command or after the user cleared it | Save disabled |
| Entry had no command and the field is still empty | Save allowed, so the name can be changed |
| `GLib.shell_parse_argv` rejects the command | Save disabled, "Check the quotes in this command." |
| Program not found | Save allowed, "Not found: PROGRAM. Use the full path; ~ and $HOME do not work here." A program that starts with `/`: "Not found: PROGRAM. Check the path." |
| A changed command has a `%` that is not part of `%%` | Save allowed, "% has a special meaning here. Write %% for a plain %." |

Show a message for an empty field only after the user has changed it.

Save writes only the fields that changed. Saving with no change closes the window and writes nothing, so a link stays a link. Read the file again just before writing, so changes made elsewhere to other keys survive. If the file is gone, keep the window open and show "This entry no longer exists."

When the command changes, also remove `TryExec` and, if `DBusActivatable` is present, set it to false. Both belong to the old command: a stale `TryExec` can block the entry, and D-Bus activation ignores `Exec`.

When the name changes, write the key it was read from. `GLib.KeyFile.get_locale_for_key` returns that locale, or None for plain `Name`.

## Removal and Undo

The bin removes the entry at once and shows "Shutter removed" with Undo for 10 seconds **(call)**.

1. Rename `x.desktop` to `.x.desktop.startup-apps-removed` in the same folder. The session reads only names ending in `.desktop`, so it ignores this file.
2. Undo renames it back. A rename keeps the content, permissions, dates and link target.
3. When the toast ends or the window closes, delete the renamed file. A renamed file that is still there at the next removal of the same entry is restored first, as Undo does, so it is not overwritten. Leftovers with this suffix at startup come from a failed Undo or a killed app. Restore them like Undo does, so nothing is lost without a word.

Only the last removal can be undone, so one key press, double-click or triple-click removes at most one entry: ignore Enter and Space while they repeat, and ignore a mouse removal whose press came within the system's double-click time of the previous press on a bin. A new removal first dismisses the previous toast, which makes step 3 run for it.

If `x.desktop` exists again when Undo is pressed, never overwrite it. If both are the same (same link target, or two regular files with the same bytes), delete the renamed file and show "Shutter is already back." If they differ, restore the removed one under the first free name (`x-2.desktop`, `x-3.desktop`) and show "Shutter restored as a second entry."

If a system folder has a file with the same name, removing the user's file makes the session use the system one. The toast then says "NAME removed. The system entry with the same name is used again." To keep such an app off, turn it off and do not remove it. The system folders are `gnome/autostart` under each `XDG_DATA_DIRS` folder and `autostart` under each `XDG_CONFIG_DIRS` folder. None of the five current entries has a system twin.

Toast order was tested on libadwaita 1.1.7: pressing Undo runs the action before `dismissed`, and calling `dismiss()` also emits `dismissed`. Closing the window does not emit it, so handle closing separately.

## Entry rules and test results

Tests ran on 2026-12-24 with temporary folders, against gnome-session 42.0, systemd 249.11 and GLib 2.72.4. The real startup folder and `/etc` were only read.

### 1. On and off

GNOME's session manager starts these entries itself on this machine: the running startup apps are its child processes, and `xdg-desktop-autostart.target`, which would start systemd's generated units, is inactive.

| Keys in the file | GNOME session 42 (source) | Stock tool (run) | systemd 249 generator (run) |
|---|---|---|---|
| `X-GNOME-Autostart-enabled=false` | Off | Shown, unticked | Unit made, so it ignores the key |
| `Hidden=true` | Off | Not shown | No unit |
| Both | Off | Not shown | No unit |

The stock tool writes `X-GNOME-Autostart-enabled=false` when you untick and `true` when you tick.

- Off: set `X-GNOME-Autostart-enabled=false`. Leave `Hidden` alone.
- On: set `X-GNOME-Autostart-enabled=true` and remove `Hidden`.
- An entry reads as on when `Hidden` is not true, and `X-GNOME-Autostart-enabled` is absent or true. An invalid `Hidden` value counts as false; an invalid `X-GNOME-Autostart-enabled` value counts as false, so off. The session does the same.

Shutter has both keys, so the stock tool does not list it today. Turning it on once in this app fixes that.

Known limit: a desktop that starts entries through systemd's generator would run entries that are off. The generator's current upstream source does not read the GNOME key either. Check this before moving to a newer Ubuntu. The fix would be to write `Hidden=true` as well, at the cost of the stock tool hiding the entry.

### 2. Editing a file

Use `GLib.KeyFile` with `KEEP_COMMENTS | KEEP_TRANSLATIONS`, then `save_to_file()`.

- Five real files came back byte for byte the same after load and save, including one with 199 lines of translations and one with extra action groups. Setting a key added one line, plus a blank line before a following group.
- An odd test file kept its comments, order, unknown keys and other groups. Only spacing changed: `X = y` became `X=y`, and blank lines appeared next to comments.
- `save_to_file()` writes a temporary file and renames it over the old one. On a link, it replaced the link with a regular file and left the target unchanged. In a read-only folder it failed and left the old file and no leftovers.
- It resets permissions (0640 and 0775 both became 0664). After replacing a regular file, set its old mode again.

### 3. Can the entry start?

Load the file with `Gio.DesktopAppInfo.new_from_filename()`. The session uses the same loader. PyGObject raises `TypeError` when the loader refuses a file.

| Entry | Loader result |
|---|---|
| Quoted path that exists; any of the 72 installed apps | Loads |
| Field codes; `env X=y cmd`; `sh -c "..."` | Loads; only the first word is checked |
| Program missing, by path or name, or a quoted path with spaces | Refused |
| `~/bin/x` or `$HOME/bin/x` | Refused; nothing expands them |
| `TryExec` missing, bad quotes, or no `Type` | Refused |
| No `Exec` | Loads, with no command line |

Show the first line that applies:

1. The key file cannot be loaded or has no `[Desktop Entry]` group: "Cannot be read". See States.
2. `get_show_in(None)` is false: "Does not start on this desktop".
3. Refused, and `TryExec` or the first word of `Exec` does not exist: "Not found: PROGRAM", with the home folder shown as `~`.
4. Refused for another reason, or no command and no `DBusActivatable=true`: "Cannot start. Check the command."

`env X=y missing` and `sh -c "missing"` get no warning. That follows the rule to prefer no warning over a false one.

The switch, Edit and bin still work on entries with warnings 2 to 4.

### 4. Adding an installed app

Load the app's own `.desktop` file, set the two keys below, and save it as `<desktop ID>` in the user's folder. This keeps the icon, translations and `TryExec`.

- Apply the On rule from section 1.
- If `DBusActivatable` is present, set it to false. With it true and a D-Bus style file name, GLib did not run `Exec` at all; with false it did. 16 of the 72 apps have it. This makes the command shown in Edit the one that runs.
- Leave `Exec` as it is. With no files to open, GLib dropped `%f %F %u %U %d`, and filled `%i`, `%c`, `%k` and `%%` correctly. `%U`, `%u`, `%F` and `%f` are the only codes in the 72 apps.
- Snap apps need nothing special. Their `Exec` is a plain `/snap/bin/...` path and their icons use the `current` folder. No snap was launched in the tests.
- Flatpak is not installed here, so this is untested. Its apps use the same kind of file, so they follow the same path.

File names:

- An installed app keeps its desktop ID. If that file already exists, even as a broken link, the app shows as Added and nothing is overwritten. Check again just before writing.
- A custom command becomes `custom-<name>.desktop`: lower case, with each run of characters outside `a-z0-9` turned into `-`. If nothing is left, for example with a Persian name, use `custom-command`. If the name is taken in the user's folder or a system folder, add `-2`, `-3` and so on. The prefix keeps a custom "Firefox" from marking the installed one as Added.
- A custom entry has `Type=Application`, `Name`, `Exec` and `X-GNOME-Autostart-enabled=true`.
- None of the 72 visible apps shares an ID with a file in `/etc/xdg/autostart`. If one ever does, the user's copy replaces it for this user, which is the standard rule.

## Data safety

- Write only inside `$XDG_CONFIG_HOME/autostart`, normally `~/.config/autostart`. Never write to a link's target.
- Turning a linked entry on or off, or editing it, replaces the link with a local copy.
- Create the folder on first write, with mode 0700.
- Never overwrite a file when adding.

Some apps manage their own entry. Windscribe recreated its link at the second it started on 2026-12-24. If you turn it off here and later open it by hand, it may turn its entry back on. The app shows the new state and does not fight it.

## States

| State | What the user sees |
|---|---|
| No entries, or no folder | A `system-run-symbolic` icon, "No Startup Apps", "Add apps that should start when you log in.", and an "Add App" button |
| No search results | The message in Add window, with "Custom command" still there |
| Switch cannot be saved | The switch returns to its old value. Toast: "Could not save NAME. Check that the startup folder can be written." |
| Add fails | The button stays "Add". Same message, in the Add window |
| Form cannot be saved | The window stays open with the text kept, and the same message |
| Removal or Undo fails | The list shows what is really on disk. Toast: "Could not remove NAME." or "Could not restore NAME." |
| Startup folder cannot be made, from the menu | Toast: "Could not open the startup folder." With no file manager, GTK shows its own message |
| Entry cannot be read | Row with the file name, warning icon and "Cannot be read". No switch, no Edit; the bin works |
| Entry cannot start | Warning icon and the text from section 3 |
| Folder changed by another program | The list updates by itself |

A window shows one failure toast at a time: a new message replaces the old one.

For outside changes, use one `Gio.FileMonitor` on the folder. Reload about 200 ms after the last event. It also worked when the folder did not exist at first. Compare the reloaded entries with the shown ones, and rebuild only if they differ, so the app's own writes do not disturb the keyboard focus. After a rebuild, put focus back on the same entry if it still exists. The Add window updates its "Added" marks from the same reload.

## Keyboard and accessibility

| Key | Action |
|---|---|
| Tab, arrows, Enter, Space | Reach and use every row, switch and button |
| Ctrl+N | Add app |
| Ctrl+Z | Undo the last removal while its toast is visible |
| Ctrl+W, Ctrl+Q | Close the current window, About included |
| Esc | Close the Add window or the form without saving |
| Enter in the form | Save, when allowed |

After a removal, focus moves to the next row's bin, or to the previous row's if it was the last, or to "Add App" if the list is now empty.

Set accessible labels explicitly: "Start NAME at login" on the switch, "Remove NAME" on the bin, "Add NAME" on Add, "Add app" and "Menu" in the header. A tooltip alone is not enough: in a test, a screen reader would have seen the bin as "GtkImage". Warnings use an icon and text, so colour is never the only sign. Light and dark mode follow the system.

## Testing

Automatic, with `python3 -m pytest`, using pytest's `tmp_path` for the user, system and application folders. The entry functions take the folder as an argument or read it at call time, so no test touches the real one. No display is needed.

- On and off: each key combination from section 1, and invalid values.
- Edits keep comments, translations, unknown keys, other groups and the file mode.
- A linked entry becomes a local copy and its target keeps its bytes.
- Each row of the table in section 3, including the cases that must not warn.
- Adding: ID kept, `DBusActivatable` turned off, nothing overwritten, broken link counts as taken.
- Custom names: spaces, Persian, a name already taken in the user or system folder.
- A command with quotes, a backslash and `%%` comes back the same after save and load.
- Editing the command removes `TryExec`. Editing a translated name changes the right key.
- Remove and Undo: file and link, exact bytes, mode and link target; Undo when the name exists again, with the same and with different contents; leftovers restored at startup.
- Write to a read-only folder fails and changes nothing.
- `install.sh` and `--uninstall` with a temporary `HOME`.

On the running app, also with a temporary folder:

`dbus-run-session -- env XDG_CONFIG_HOME=/some/temp/folder ./startup_apps.py`

`dbus-run-session` matters. The app allows one instance, so without it a test run would only bring up an already open copy that uses the real folder. A temporary config folder also hides your desktop theme setting, so for dark mode run `gsettings set org.gnome.desktop.interface color-scheme prefer-dark` inside the same `dbus-run-session` and with the same `XDG_CONFIG_HOME`, before the app. That was tested: it changes only the temporary setting. `ADW_DEBUG_COLOR_SCHEME` has no effect in this libadwaita build.

- Every screen and state above, in light and dark, with a very long name and with `&` and `<` in a name.
- A full pass with the keyboard only, and labels read with Orca or an accessibility inspector.
- The switch returns to its old value when the folder is read-only.
- Files added, changed and removed from a terminal while the app is open.
- The stock tool, run on the same temporary folder, shows the same on and off states. It does not list entries with `Hidden=true`; that is expected.
- After install: the icon in the app menu and the dock.

Last, Ramin turns one real entry off and another on, then logs out and in when it suits him. This is the only check of a real login.

## Left to the builder

Function names, the icon drawing, exact spacing, how rows are refreshed, and the About text.
