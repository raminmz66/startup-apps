import os, subprocess, sys
from pathlib import Path
import pytest

os.environ["XDG_CURRENT_DESKTOP"] = "ubuntu:GNOME"  # GLib reads it once
import startup_apps as sa

ON, OFF = "X-GNOME-Autostart-enabled=true", "X-GNOME-Autostart-enabled=false"
HEAD = "[Desktop Entry]\nType=Application\n"


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    for var, sub in {"HOME": "home", "XDG_CONFIG_HOME": "config", "XDG_CONFIG_DIRS": "etc", "XDG_DATA_DIRS": "share"}.items():
        monkeypatch.setenv(var, str(tmp_path / sub))
    monkeypatch.setenv("LANGUAGE", "en")
    return tmp_path / "config" / "autostart"


def put(path, *lines, head=HEAD):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(head + "".join(line + "\n" for line in lines))
    return path


def lines(path):
    return [line for line in path.read_text().splitlines() if line]


@pytest.mark.parametrize("keys, enabled", [
    ([], True), ([ON], True), ([OFF], False), (["Hidden=true"], False), (["Hidden=true", OFF], False),
    (["Hidden=true", ON], False), (["Hidden=false"], True), (["Hidden=yes"], True),
    (["X-GNOME-Autostart-enabled=yes"], False),
])
def test_enabled(folder, keys, enabled):
    assert sa.read_entry(put(folder / "x.desktop", "Name=X", "Exec=sh", *keys)).enabled is enabled


def test_off_leaves_hidden_alone_and_on_removes_it(folder):
    path = put(folder / "x.desktop", "Name=X", "Exec=sh", "Hidden=true")
    sa.set_enabled(path, False)
    assert OFF in lines(path) and "Hidden=true" in lines(path)
    sa.set_enabled(path, True)
    assert ON in lines(path) and "Hidden" not in path.read_text()


def test_save_keeps_everything_else_and_the_mode(folder):
    path = put(folder / "x.desktop", "# note", "Name=X", "Name[fa]=نام", "Exec=sh", "X-Odd=1", "",
               "[Desktop Action new]", "Name=New", "Exec=foo")
    before = lines(path)
    path.chmod(0o640)
    sa.set_enabled(path, False)
    after = lines(path)
    after.remove(OFF)
    assert after == before
    assert path.stat().st_mode & 0o777 == 0o640


@pytest.mark.parametrize("change", [
    lambda p: sa.set_enabled(p, False),
    lambda p: sa.edit_entry(sa.read_entry(p), "New", "sh"),
])
def test_a_link_becomes_a_copy(folder, tmp_path, change):
    target = put(tmp_path / "target", "Name=X", "Exec=sh")
    before = target.read_bytes()
    path = folder / "x.desktop"
    folder.mkdir(parents=True)
    path.symlink_to(target)
    change(path)
    assert not path.is_symlink() and target.read_bytes() == before


def test_warnings(folder, tmp_path):
    good = put(tmp_path / "a b" / "run")
    good.chmod(0o755)
    script = put(tmp_path / "script")
    script.chmod(0o644)
    broken = "Cannot start. Check the command."
    for keys, warning in [
        ([f'Exec="{good}" %U'], ""), (["Exec=env X=y /no/such"], ""), (['Exec=sh -c "missing"'], ""),
        (["Exec=sh", "Hidden=true"], ""), (["DBusActivatable=true"], ""),
        (["Exec=/no/such"], "Not found: /no/such"), (["Exec=nope x"], "Not found: nope"),
        (['Exec="/no/such dir/a" b'], "Not found: /no/such dir/a"),
        ([f"Exec={tmp_path}/home/bin/x"], "Not found: ~/bin/x"),
        (["Exec=~/bin/x"], "Not found: ~/bin/x"), (["Exec=$HOME/bin/x"], "Not found: $HOME/bin/x"),
        (["Exec=sh", "TryExec=nope"], "Not found: nope"),
        (["Exec=/no/such", "OnlyShowIn=KDE;"], "Does not start on this desktop"),
        (['Exec=sh -c "abc'], broken), ([], broken), ([f"Exec={script}"], broken),
    ]:
        assert sa.read_entry(put(folder / "x.desktop", "Name=X", *keys)).warning == warning, keys
    no_type = put(folder / "x.desktop", "Name=X", "Exec=sh", head="[Desktop Entry]\n")
    assert sa.read_entry(no_type).warning == broken
    no_type = put(folder / "x.desktop", "Name=X", "Exec=sh", "OnlyShowIn=KDE;", head="[Desktop Entry]\n")
    assert sa.read_entry(no_type).warning == "Does not start on this desktop"


def test_a_file_in_the_current_folder_is_not_the_program(folder, tmp_path, monkeypatch):
    put(tmp_path / "nope")
    monkeypatch.chdir(tmp_path)
    assert sa.read_entry(put(folder / "x.desktop", "Name=X", "Exec=nope")).warning == "Not found: nope"


def test_user_folder_without_xdg_config_home(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert sa.user_folder() == tmp_path / "home" / ".config" / "autostart"


def test_unreadable(folder):
    put(folder / "garbage.desktop", head="garbage\n")
    put(folder / "empty.desktop", head="")
    put(folder / "other.desktop", head="[Other]\na=1\n")
    (folder / "link.desktop").symlink_to("/no/such")
    entries = sa.list_entries()
    assert [e.name for e in entries] == ["empty.desktop", "garbage.desktop", "link.desktop", "other.desktop"]
    assert all(e.warning == "Cannot be read" and not e.readable for e in entries)


def test_names(folder, monkeypatch):
    path = put(folder / "x.desktop", "Name=X", "Name[fa]=نام", "Comment=C", "Icon=foo.png", "Exec=/no/such")
    assert sa.read_entry(path)[1:5] == ("X", "/no/such", "C", "foo")
    monkeypatch.setenv("LANGUAGE", "fa")
    assert sa.read_entry(path).name == "نام"
    for raw in (b"Name=\xff", b"Name=  ", b"X-A=1"):
        path.write_bytes(HEAD.encode() + raw + b"\nExec=sh\n")
        assert sa.read_entry(path).name == "x.desktop"


def test_list(folder):
    assert sa.list_entries() == []
    for name in ("beta", "Alpha", "Gamma"):
        put(folder / f"{name}.desktop", f"Name={name}", "Exec=sh", "NoDisplay=true")
    put(folder / "notes.txt")
    (folder / "dir.desktop").mkdir()
    assert [e.name for e in sa.list_entries()] == ["Alpha", "beta", "Gamma"]


def test_edit_without_a_change_writes_nothing(folder, tmp_path):
    folder.mkdir(parents=True)
    path = folder / "x.desktop"
    path.symlink_to(put(tmp_path / "target", "Name=X", "Exec=sh"))
    sa.edit_entry(sa.read_entry(path), " X ", "sh ")
    assert path.is_symlink()


def test_edit_name_changes_the_key_it_was_read_from(folder, monkeypatch):
    monkeypatch.setenv("LANGUAGE", "fa")
    path = put(folder / "x.desktop", "Name=X", "Name[fa]=نام", "Exec=sh", "TryExec=sh")
    sa.edit_entry(sa.read_entry(path), "نو", "sh")
    assert lines(path)[2:] == ["Name=X", "Name[fa]=نو", "Exec=sh", "TryExec=sh"]


def test_edit_command(folder):
    path = put(folder / "x.desktop", "Name=X", "Exec=sh", "TryExec=sh", "DBusActivatable=true")
    entry = sa.read_entry(path)
    with path.open("a") as f:
        f.write("X-Other=1\n")
    command = 'sh -c "echo \\"q\\" \\\\ 50%% && $X"'
    sa.edit_entry(entry, "X", command)
    assert sa.read_entry(path).command == command
    assert "TryExec" not in path.read_text()
    assert {"DBusActivatable=false", "X-Other=1", "Name=X"} <= set(lines(path))


def test_changes_to_a_vanished_entry_fail(folder):
    path = put(folder / "x.desktop", "Name=X", "Exec=sh")
    entry = sa.read_entry(path)
    path.unlink()
    with pytest.raises(FileNotFoundError):
        sa.edit_entry(entry, "Y", "sh")
    for change in (lambda: sa.set_enabled(path, False), lambda: sa.remove_entry(path)):
        with pytest.raises(sa.ERRORS):
            change()
    assert list(folder.iterdir()) == []


def test_add_app(folder, tmp_path):
    source = put(tmp_path / "share" / "org.x.App.desktop", "Name=X", "Name[fa]=نام", "Icon=x", "Exec=sh %U",
                 "TryExec=sh", "DBusActivatable=true", "Hidden=true")
    before = source.read_bytes()
    path = sa.add_app(source, "org.x.App.desktop")
    assert path == folder / "org.x.App.desktop" and folder.stat().st_mode & 0o777 == 0o700
    assert set(lines(path)) == set(lines(source)) - {"DBusActivatable=true", "Hidden=true"} | {"DBusActivatable=false", ON}
    assert source.read_bytes() == before
    path.write_text("mine")
    with pytest.raises(FileExistsError):
        sa.add_app(source, "org.x.App.desktop")
    assert path.read_text() == "mine"
    path.unlink()
    path.symlink_to("/no/such")
    with pytest.raises(FileExistsError):
        sa.add_app(source, "org.x.App.desktop")
    assert path.is_symlink()


def test_add_app_does_not_invent_a_dbus_key(tmp_path):
    source = put(tmp_path / "a.desktop", "Name=X", "Exec=sh")
    assert "DBusActivatable" not in sa.add_app(source, "a.desktop").read_text()


def test_add_custom(folder, tmp_path):
    path = sa.add_custom("My App!", "sh -c 'a b'")
    assert path == folder / "custom-my-app.desktop"
    assert set(lines(path)) == {"[Desktop Entry]", "Type=Application", "Name=My App!", "Exec=sh -c 'a b'", ON}
    put(tmp_path / "etc" / "autostart" / "custom-my-app-2.desktop")
    put(tmp_path / "share" / "gnome" / "autostart" / "custom-my-app-3.desktop")
    assert sa.add_custom("My App!", "sh").name == "custom-my-app-4.desktop"
    assert sa.add_custom("پشتیبان", "sh").name == "custom-command.desktop"
    assert len(sa.add_custom("a" * 300, "sh").name) < 200


def test_remove_and_restore(folder, tmp_path):
    path = put(folder / "x.desktop", "Name=X", "Exec=sh")
    path.chmod(0o640)
    before = path.read_bytes(), path.stat().st_mode, path.stat().st_mtime_ns
    hidden = sa.remove_entry(path)
    assert hidden == folder / ".x.desktop.startup-apps-removed" and sa.list_entries() == []
    assert sa.restore_entry(hidden) == "restored"
    assert (path.read_bytes(), path.stat().st_mode, path.stat().st_mtime_ns) == before
    path.unlink()
    path.symlink_to("/no/such")
    assert sa.restore_entry(sa.remove_entry(path)) == "restored"
    assert os.readlink(path) == "/no/such"


def test_restore_when_the_entry_is_back(folder, tmp_path):
    path = put(folder / "x.desktop", "Name=X")
    hidden = sa.remove_entry(path)
    put(path, "Name=X")
    assert sa.restore_entry(hidden) == "same" and list(folder.iterdir()) == [path]
    hidden = sa.remove_entry(path)
    put(path, "Name=Other")
    assert sa.restore_entry(hidden) == "second"
    assert "Name=Other" in path.read_text() and "Name=X" in (folder / "x-2.desktop").read_text()
    path.unlink()
    target = put(tmp_path / "target", "Name=X")
    path.symlink_to(target)
    hidden = sa.remove_entry(path)
    path.symlink_to(target)
    assert sa.restore_entry(hidden) == "same"
    hidden = sa.remove_entry(path)
    put(path, "Name=X")  # same bytes, but a file and not a link
    assert sa.restore_entry(hidden) == "second"


def test_remove_keeps_a_leftover_copy(folder):
    path = put(folder / "x.desktop", "Name=Old")
    sa.remove_entry(path)  # its Undo failed, so the hidden copy stayed
    put(path, "Name=New")
    hidden = sa.remove_entry(path)
    assert "Name=New" in lines(hidden) and "Name=Old" in lines(folder / "x-2.desktop")


def test_restore_leftovers(folder):
    sa.restore_leftovers()  # no folder yet
    gone, back = put(folder / "gone.desktop", "Name=G"), put(folder / "back.desktop", "Name=Old")
    sa.remove_entry(gone)
    sa.remove_entry(back)
    put(back, "Name=New")
    sa.restore_leftovers()
    assert sorted(p.name for p in folder.iterdir()) == ["back-2.desktop", "back.desktop", "gone.desktop"]
    assert "Name=New" in lines(back) and "Name=Old" in lines(folder / "back-2.desktop")


def test_one_leftover_that_fails_does_not_stop_the_others(folder, monkeypatch):
    for name in ("a", "b"):
        sa.remove_entry(put(folder / f"{name}.desktop", "Name=X"))
    restore, calls = sa.restore_entry, []

    def fail_first(hidden):
        calls.append(hidden)
        if len(calls) == 1:
            raise PermissionError(hidden)
        return restore(hidden)

    monkeypatch.setattr(sa, "restore_entry", fail_first)
    sa.restore_leftovers()
    assert len(calls) == 2 and calls[0].exists() and not calls[1].exists()


def test_read_only_folder(folder, tmp_path):
    path = put(folder / "x.desktop", "Name=X", "Exec=sh")
    hidden = sa.remove_entry(put(folder / "y.desktop", "Name=Y"))
    before = {p: p.read_bytes() for p in folder.iterdir()}
    folder.chmod(0o555)
    try:
        for change in (lambda: sa.set_enabled(path, False), lambda: sa.edit_entry(sa.read_entry(path), "Y", "sh"),
                       lambda: sa.add_app(path, "z.desktop"), lambda: sa.add_custom("Z", "sh"),
                       lambda: sa.remove_entry(path), lambda: sa.restore_entry(hidden)):
            with pytest.raises(sa.ERRORS):
                change()
        assert {p: p.read_bytes() for p in folder.iterdir()} == before
    finally:
        folder.chmod(0o755)


def test_system_twin(tmp_path):
    put(tmp_path / "etc" / "autostart" / "a.desktop")
    put(tmp_path / "share" / "gnome" / "autostart" / "b.desktop")
    assert sa.has_system_twin("a.desktop") and sa.has_system_twin("b.desktop") and not sa.has_system_twin("c.desktop")


@pytest.mark.parametrize("raw, readable", [(b"\xff\xfe=1", True), (b"X-\xc3=1", True), (b"Name[\xff]=a", False)])
def test_bytes_that_are_not_utf8_in_a_key(folder, raw, readable):
    path = put(folder / "x.desktop", "Name=X", "Exec=sh", "TryExec=sh")
    path.write_bytes(path.read_bytes() + raw + b"\n")
    before = path.read_bytes()
    entry = sa.read_entry(path)
    assert entry.readable is readable
    if readable:
        sa.edit_entry(entry, "Y", "sh -c x")
        sa.set_enabled(path, False)
        assert raw in path.read_bytes() and sa.read_entry(path).command == "sh -c x"
    else:
        with pytest.raises(sa.ERRORS):
            sa.set_enabled(path, False)
        assert path.read_bytes() == before


def test_an_emptied_entry_is_not_written_to(folder):
    path = put(folder / "x.desktop", head="")
    with pytest.raises(sa.ERRORS):
        sa.set_enabled(path, False)
    assert path.read_bytes() == b""


def test_a_file_name_that_is_not_utf8(folder):
    path = put(folder / os.fsdecode(b"\xff.desktop"), "Exec=sh")
    before = path.read_bytes()
    assert sa.read_entry(path).name == "\ufffd.desktop"
    with pytest.raises(sa.ERRORS):
        sa.set_enabled(path, False)
    assert path.read_bytes() == before


def test_import_needs_no_display():
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    code = "import startup_apps; startup_apps.MainWindow"
    assert subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parent, env=env).returncode == 0


def test_restore_over_a_broken_link(folder):
    path = put(folder / "x.desktop", "Name=X")
    hidden = sa.remove_entry(path)
    path.symlink_to("/no/such")
    assert sa.restore_entry(hidden) == "second"
    assert os.readlink(path) == "/no/such"


def test_add_custom_skips_a_broken_link(folder):
    folder.mkdir(parents=True)
    link = folder / "custom-a.desktop"
    link.symlink_to("/no/such")
    assert sa.add_custom("A", "sh").name == "custom-a-2.desktop"
    assert os.readlink(link) == "/no/such"


def test_a_command_edit_keeps_a_name_changed_elsewhere(folder):
    path = put(folder / "x.desktop", "Name=X", "Exec=sh")
    entry = sa.read_entry(path)
    put(path, "Name=Changed elsewhere", "Exec=sh")
    sa.edit_entry(entry, "X", "sh -c y")
    assert {"Name=Changed elsewhere", "Exec=sh -c y"} <= set(lines(path))


def test_restore_when_a_link_to_another_target_is_back(folder, tmp_path):
    first, second = put(tmp_path / "first", "Name=X"), put(tmp_path / "second", "Name=X")
    folder.mkdir(parents=True)
    path = folder / "x.desktop"
    path.symlink_to(first)
    hidden = sa.remove_entry(path)
    path.symlink_to(second)
    assert sa.restore_entry(hidden) == "second"
    assert os.readlink(path) == str(second) and os.readlink(folder / "x-2.desktop") == str(first)


def test_restore_when_the_entry_that_is_back_cannot_be_read(folder):
    path = put(folder / "x.desktop", "Name=X")
    hidden = sa.remove_entry(path)
    put(path, "Name=X").chmod(0)
    assert sa.restore_entry(hidden) == "second"
    assert "Name=X" in (folder / "x-2.desktop").read_text() and path.stat().st_mode & 0o777 == 0


def app(id="a.desktop", name="A", comment="", command="a %U", program="/bin/a"):
    return sa.App(id, Path("/x"), name, comment, command, program, "")


def test_app_line():
    a, b, c = app(comment="Note"), app(id="b.desktop", name="B"), app(id="c.desktop", program="/snap/bin/a")
    assert sa.app_line(a, [a, b]) == "Note"
    assert sa.app_line(b, [a, b]) == "a %U"
    assert [sa.app_line(x, [a, b, c]) for x in (a, c)] == ["/bin/a", "/snap/bin/a"]


def test_matches():
    a = app(name="Text Editor", comment="Write", command="gedit %U")
    assert all(sa.matches(a, q) for q in ("", "EDIT", "write", "GEDIT", " text "))
    assert not sa.matches(a, "firefox")


def test_installed_apps(tmp_path):
    # GLib reads XDG_DATA_DIRS once per process, so ask a fresh one.
    share = tmp_path / "data" / "applications"
    put(share / "b.desktop", "Name=Beta", "Exec=sh -c b")
    put(share / "a.desktop", "Name=alpha", "Comment=First", "Exec=sh %U", "Icon=x")
    put(share / "hidden.desktop", "Name=Hidden", "Exec=sh", "NoDisplay=true")
    put(share / os.fsdecode(b"bad\xff.desktop"), "Name=Bad name", "Exec=sh")
    code = "import startup_apps as sa\nfor a in sa.installed_apps(): print(*a, sep='|')"
    env = dict(os.environ, XDG_DATA_DIRS=str(share.parent), XDG_DATA_HOME=str(tmp_path / "none"))
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=Path(sa.__file__).parent,
                         capture_output=True, text=True, check=True).stdout
    assert out.splitlines() == [f"a.desktop|{share}/a.desktop|alpha|First|sh %U|sh|x",
                                f"b.desktop|{share}/b.desktop|Beta||sh -c b|sh|"]


def test_check_command(tmp_path):
    script = put(tmp_path / "script")
    script.chmod(0o644)
    tail = " Use the full path; ~ and $HOME do not work here."
    percent = "% has a special meaning here. Write %% for a plain %."
    for command, old, expected in [
        ("sh", None, (True, "")), ("", "", (True, "")), (" ", None, (False, "Enter a command.")),
        ("", "sh", (False, "Enter a command.")), ('sh "a', None, (False, "Check the quotes in this command.")),
        ("nope a", None, (True, "Not found: nope." + tail)), ("~/x", None, (True, "Not found: ~/x." + tail)),
        ("/no/such a", None, (True, "Not found: /no/such. Check the path.")),
        ("sh 50%", None, (True, percent)), ("sh 50%%", None, (True, "")), ("sh %%%", "", (True, percent)),
        ("sh %U", "sh %U", (True, "")), ("sh %U", " sh %U ", (True, "")), ("sh  %U", "sh %U", (True, percent)),
        (str(script), None, (True, "Cannot start. Check the command.")),
    ]:
        assert sa.check_command(command, old) == expected, (command, old)


# The installer, always with a temporary HOME

ROOT = Path(__file__).parent


def install(home, *args, **env):
    return subprocess.run([str(ROOT / "install.sh"), *args], cwd=home, env={**os.environ, "HOME": str(home), **env},
                          capture_output=True, text=True)


def files(home):
    return sorted(str(p.relative_to(home)) for p in home.rglob("*") if p.is_file())


def test_install_and_uninstall(tmp_path):
    home = tmp_path / "my home"
    mine = put(home / ".config" / "autostart" / "mine.desktop", "Name=M")
    assert install(home).returncode == 0
    entry = home / ".local/share/applications" / f"{sa.APP_ID}.desktop"
    assert files(home) == [".config/autostart/mine.desktop", ".local/bin/startup-apps",
                           f".local/share/applications/{sa.APP_ID}.desktop",
                           f".local/share/icons/hicolor/scalable/apps/{sa.APP_ID}.svg"]
    assert f'Exec="{home}/.local/bin/startup-apps"' in lines(entry) and f"StartupWMClass={sa.APP_ID}" in lines(entry)
    assert os.access(home / ".local/bin/startup-apps", os.X_OK)
    assert subprocess.run(["desktop-file-validate", entry]).returncode == 0
    assert install(home).returncode == 0  # again, as an update
    assert install(home, "--uninstall").returncode == 0
    assert files(home) == [".config/autostart/mine.desktop"] and mine.exists()
    assert install(home, "--uninstall").returncode == 0  # nothing left to remove


def test_install_without_gtk(tmp_path):
    home, fake = tmp_path / "home", tmp_path / "fake"
    home.mkdir()
    fake.mkdir()
    (fake / "gi.py").write_text("raise ImportError")
    result = install(home, PYTHONPATH=str(fake))
    assert result.returncode == 1 and files(home) == []
    assert "sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1" in result.stdout + result.stderr
    assert "then run ./install.sh again:" in result.stderr


def test_install_refuses_an_unknown_argument(tmp_path):
    for args in (["--help-me"], ["--uninstall", "now"]):
        assert install(tmp_path, *args).returncode == 2
    assert not (tmp_path / ".local").exists()


def test_install_refreshes_an_existing_icon_cache(tmp_path):
    home = tmp_path / "home"
    cache = home / ".local/share/icons/hicolor/icon-theme.cache"
    put(cache.parent / "scalable/apps/other.svg", head="<svg/>")  # with no icons at all, GTK drops the cache
    for args in ([], ["--uninstall"]):
        cache.write_text("stale")
        assert install(home, *args).returncode == 0
        assert cache.read_bytes() != b"stale"
