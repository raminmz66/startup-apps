# Startup Apps roadmap

Current step: version 1 is finished and public (2026-12-24). The next step is the login test below.

The design and the reasons behind it are in [the design document](docs/superpowers/specs/2026-12-24-startup-apps-design.md).

## Done

- [x] Main window: list, on/off switch, remove with Undo
- [x] Add window: installed apps with search, or your own command
- [x] Edit window
- [x] Icon and installer
- [x] MIT license, public repository

## Next

- [ ] Login test: with one entry off and the others on, log out and in, and check that the right apps start. All other checks ran on test folders.

## Ideas, not decided

- [ ] Screenshot in the README

## Known limits

- An app removed less than 10 seconds before a logout is back in the list the next time Startup Apps opens.
- Some apps write their own startup entry when they open, so they can turn themselves back on.
- Not tested: Orca, Flatpak apps, touch screens.
