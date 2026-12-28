# Contributing

Thanks for helping. This is a small project for one laptop and one keypad, so the bar is simply: it works, it is tested where it can
be, and it does not surprise the user.

## Reporting problems

* Run `l51cc doctor` and paste it into the issue (the template asks for it). It lists your model, kernel, loaded drivers and every
  health check, and contains no personal data.
* Keydial problems: also paste `l51cc dial --status`, and say whether `sudo libinput list-devices | grep -A8 Keydial` shows
  `tablet-pad`.
* Something that "almost works" on another Clevo laptop or Huion device is a useful report too.

## Running from a checkout

```sh
git clone https://github.com/manaphassan/L51-Control-Center.git && cd L51-Control-Center
bash install-drivers.sh      # builds and signs the Clevo drivers, installs the udev rules (asks for your password)
python3 -m l51cc window      # run from the checkout, no install needed
python3 -m l51cc dial --dump # Keydial: print clean dial steps and key numbers (stop the service first)
```

Python 3.10+, GTK 4, libadwaita and PyGObject for the window; the tray additionally needs GTK 3 and AppIndicator. The core
(`hw`, `control`, `dial`, `health`, `hotkeys`, ...) has no GTK dependency.

## Tests

No hardware or display is needed:

```sh
python3 tests/test_core.py      # curves, telemetry, game detection, health checks, Keydial dial / keys / presets
python3 tests/test_hotkeys.py   # hotkey service logic
python3 tests/test_effects.py   # key glow and key positions
```

CI runs these on every push, byte-compiles everything, syntax-checks the shell scripts, validates the udev rules and builds the
RPM in a Fedora container. Please add a test next to any logic you change; the Keydial code is written so that its filter, bindings
and service can be tested with fake devices (see `tests/test_core.py`).

## Style

* Match the surrounding code: type hints, short docstrings that say *why*, no comments that restate the code.
* Anything that writes to hardware must fail safe. The fan code is the example: fans start in auto, a guard returns them to auto,
  and nothing is restored from a previous session.
* No network calls, telemetry or new background services without a very good reason.
* Keep the UI in `l51cc/ui/` and the logic in modules that import without GTK, so it stays testable.

## Pull requests

* Small and focused; say what you tested and on which hardware.
* Update `README.md` / `docs/` and add an entry under the newest version in `CHANGELOG.md` (user-visible changes only).
* Packaging changes: `packaging/build-rpm.sh --worktree` builds the RPM from your working tree.

## Releasing (maintainer)

See [packaging/README.md](packaging/README.md#releasing): bump `VERSION`, `__version__` in `l51cc/__init__.py`, the spec `Version:` and `CHANGELOG.md`, push to `main`,
and the release workflow tags and publishes the RPMs.
