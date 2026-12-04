# Huion Keydial mini K20

L51 Control Center can run a **Huion Keydial mini K20** on Linux: all 18 keys and the dial, with a window that draws the device
and lets you click any key to set what it does. It works under Wayland and X11, needs no Huion driver and does not grab the device
(Plasma, Krita and everything else keep working normally).

![The Huion page](screenshots/huion.png)

Contents: [Set up](#set-up) · [Bluetooth](#bluetooth) · [The Huion page](#the-huion-page) · [Dial presets](#dial-presets) ·
[Command line](#command-line) · [How it works](#how-it-works) · [Troubleshooting](#troubleshooting) · [Limits](#limits)

## Set up

The K20 starts in *keyboard mode*, where its keys type letters (`k`, `g`, `l` ...) and the dial is unreliable. It has a second
*tablet mode* in which it reports real pad buttons and a dial. Linux needs two small pieces for that, both packaged by Fedora:

| Piece | What it does |
|---|---|
| `huion-switcher` | switches the K20 into tablet mode when you plug it in (udev rule) |
| `udev-hid-bpf` with `Huion__KeydialK20.bpf.o` | tells the kernel how to read the K20's tablet-mode reports |

1. Plug in the K20 and open **L51 Control Center → Health**. The row *Huion tablet mode* offers **Fix**, which installs
   `huion-switcher` (or run `sudo dnf install huion-switcher`).
2. **Unplug the K20 and plug it in again.** (Plugging it in is what runs the switch.)
3. The Health row turns green and the **Huion** page says *Keydial K20 is ready*.
4. If the *Huion dial* row says *No permission to read the dial*, the udev rule from the package is missing: reinstall the RPM or run
   `bash install-drivers.sh`, then replug.

Check it by hand with `sudo libinput list-devices | grep -A8 Keydial`: the device should list the capability `tablet-pad`.

On other distributions you need the same two pieces: [huion-switcher](https://github.com/whot/huion-switcher) and
[udev-hid-bpf](https://gitlab.freedesktop.org/libevdev/udev-hid-bpf) (the K20 program, `Huion__KeydialK20.bpf.c`, is part of it and of the kernel source tree).
Only Fedora 45 / KDE Plasma (Wayland) has been tested, with K20 firmware `HUION_T21h_220610`, over USB and Bluetooth.

## Bluetooth

The K20 also works wirelessly, with one important difference: **over Bluetooth the dial cannot rotate usefully.**

| | USB | Bluetooth |
|---|---|---|
| Keys 1-12 and 16-18 | yes | yes |
| Dial press | yes | yes |
| Dial rotation and presets | yes | **no** |
| Keys 13-15 (Ctrl / Alt / Shift) | yes | not confirmed (see below) |
| Tablet mode / `huion-switcher` | yes | not possible |

Why: tablet mode is switched on through a USB-only request, and the kernel's K20 program is USB-only, so over Bluetooth the K20
stays in *keyboard mode*. There its keys are ordinary keyboard keys (`K G L Delete`, `I D B E`, `S Z C V`, `Enter`, `Space`, `N`),
which the app recognises and maps back to key numbers, and the dial press arrives on its own interface. The dial's rotation in this
mode is a stream of large, random-looking numbers (about 60 to 90 reports for a single click, with mixed signs) that does not
follow the direction you turn, the same "unreliable" dial that the Linux kernel's own K20 program documents. If you need the dial,
connect the USB cable; the same page and bindings then work fully.

Connect it like any Bluetooth device (hold its power button until it pairs, then add it in System Settings → Bluetooth). It
shows up as `Keydial mini-NNN`. The Huion page then says *Keydial K20 is ready (Bluetooth)*.

While the service is on, it **holds the Keydial's keyboard** so its keys do not type letters into your apps; the key does whatever
you bound it to (an unbound key does nothing). Turn "Use the Keydial with L51 Control Center" off, or stop the service, and the
keys type letters again. If the service ever crashes the kernel releases the keyboard by itself.

The Huion "Ctrl+", "Alt+" and "Shift+" keys (13-15) are prefix keys in the K20's firmware. They did not send anything when pressed
on their own over Bluetooth in testing, so bind other keys over Bluetooth and use USB for those three.

## The Huion page

The page draws the K20. **Click a key** (or the dial's centre, which is the press button) to open the editor. **Press a key on
the real K20** and the same key lights up on screen, which is the easiest way to find out which is which.

Keys are numbered 1 to 18 in reading order; the dial press is called `dial`:

```
  ┌────┬────┬────┬────┐
  │ 1  │ 2  │ 3  │ 4  │         ◯ dial (turn) and its press button
  ├────┼────┼────┼────┤
  │ 5  │ 6  │ 7  │ 8  │
  ├────┼────┼────┼────┤
  │ 9  │ 10 │ 11 │ 12 │
  ├────┼────┼────┼────┤
  │ 13 │ 14 │ 15 │    │
  ├────┴────┼────┤ 16 │
  │   17    │ 18 │    │
  └─────────┴────┴────┘
```

### What a key can do

| Type | Details |
|---|---|
| **Keyboard shortcut** | Click the box and press the shortcut. A modifier on its own (Ctrl, Alt, Shift) is *held* while the key is held, so a "Ctrl" key works with the pen or mouse. *Quick pick* fills in common ones (undo, redo, save, brush size, eraser, pan ...). |
| **Mouse** | Left, right or middle click, double click, scroll up / down, optionally with Ctrl / Alt / Shift / Win held. A button click is held while the key is held. |
| **Multimedia** | Previous / next song, play / pause, volume up / down, mute. |
| **L51 action** | Anything from `l51cc keys --actions`: scenes, Boost, fan and CPU modes, keyboard light, open a page ... |
| **Dial preset** | Switch the dial to its next preset, or to a particular one. |
| **Run a program** | Start any command, for example `krita` or `flameshot gui`. |
| **Nothing** | The key does nothing here (Plasma's Drawing Tablet page can still use it). |

Holding a key holds its shortcut, so a key bound to `space` pans while you hold it, and one bound to `ctrl+z` does not repeat.

### Layouts

*Huion's default layout* fills the 18 keys the way Huion's Windows / macOS driver does: Settings (opens this page), volume down /
up, lock screen, brush size up / down, brush `B`, eraser `E`, lasso `L`, deselect `Ctrl+D`, free transform `Ctrl+T`, new layer
`Ctrl+Shift+N`, `Ctrl`, `Alt`, `Shift`, step backward `Ctrl+Alt+Z`, space and save `Ctrl+S`. *Clear all keys* empties them.
Neither touches the dial press.

Plasma's own **System Settings → Drawing Tablet** page can map the same keys. Use one or the other for a given key, not both.

## Dial presets

The dial runs one *preset* at a time. **Pressing the dial** (key `dial`) switches to the next preset in your cycle and shows its
name on screen, like the K20's own "alternate function". Out of the box it cycles zoom → scroll → brush size.

| Preset | Clockwise / counter-clockwise |
|---|---|
| Scroll | scroll down / up |
| Scroll sideways | scroll right / left |
| Zoom | Ctrl + scroll up / down (zoom in / out) |
| Volume | volume up / down |
| Keyboard backlight | brighter / dimmer (the laptop's keyboard) |
| Brush size | `]` / `[` (Krita, GIMP, Photoshop, Inkscape ...) |
| Undo / redo | `Ctrl+Shift+Z` / `Ctrl+Z` |
| Custom keys | two shortcuts you choose |

Also on the page: which presets the press cycles through, the **sensitivity** (act on every click, or only every 2nd to 5th),
**reverse direction**, and whether the preset's name is shown on screen when it changes.

## Command line

Everything on the page is available from the shell (and `--dump` is the debugging tool).

```sh
l51cc dial --status                            # settings and every key binding
l51cc dial --mode volume                       # switch the dial to a preset now
l51cc dial --cycle zoom,scroll,brush_size      # presets the dial press cycles through
l51cc dial --button 4 keys:ctrl+z              # key 4 = Undo   (keys are 1-18 as on the page, or "dial")
l51cc dial --button 17 keys:space              # key 17 = hold to pan
l51cc dial --button 13 keys:ctrl               # key 13 = hold Ctrl
l51cc dial --button 5 mouse:ctrl+left          # key 5 = Ctrl + left click
l51cc dial --button 6 run:krita                # key 6 starts Krita
l51cc dial --button 7 action:mute              # key 7 runs an L51 action
l51cc dial --button 8 dial:mode:zoom           # key 8 switches the dial to zoom
l51cc dial --button 9 none                     # key 9 does nothing
l51cc dial --button dial dial:cycle            # the dial press (this is the default)
l51cc dial --layout huion                      # Huion's default layout (or: --layout clear)
l51cc dial --mode custom --custom-cw ctrl+plus --custom-ccw ctrl+minus
l51cc dial --clicks-per-step 2                 # sensitivity; also --invert, --enable / --disable, --no-osd
l51cc dial --dump                              # foreground: print dial steps and key numbers (stop the service first)
```

A binding is one of: `none`, `keys:<shortcut>`, `mouse:[modifiers+]<left|right|middle|double|wheelup|wheeldown>`,
`run:<command>`, `action:<name>`, `dial:cycle`, `dial:mode:<preset>`. Shortcuts are written like `ctrl+shift+z`; names such as
`space`, `tab`, `esc`, `enter`, `[`, `]`, `minus`, `equal`, `plus` and `f1`...`f12` work too.

Settings live in `~/.config/l51cc/config.json` (`dial_*` and `pad_buttons`).

## How it works

* In tablet mode the kernel exposes the K20 as a tablet pad (`tablet-pad`): keys arrive as pad buttons 0 to 18 (the dial press
  is 18) and the dial as wheel events.
* **The dial chatters.** While it is touched it reports `+1, -1, +1, -1` about 60 times a second, and a real click is one extra
  notch hidden in that. The net position is reliable (one click = ±1), so a small filter tracks the position and reports a step
  only when it leaves the chatter band. This is why a plain "wheel" mapping feels random and this does not.
* The `l51cc dial` service (started by the tray; it idles until a K20 is plugged in or connected) reads the pad read-only and
  sends the result through one virtual keyboard-and-mouse device (`L51 pad`) created with `/dev/uinput`.
* Over USB nothing is grabbed, so Plasma still sees the pad. That is why a key should be mapped in one place only. Over Bluetooth
  the Keydial's keyboard is grabbed (see [Bluetooth](#bluetooth)) because its keys are otherwise typed as letters.

## Troubleshooting

| Symptom | Fix |
|---|---|
| The page says *Keydial is in keyboard mode* | Install `huion-switcher` (Health → Fix), then **unplug and replug** the K20. |
| The K20's keys type letters | Same: it is in keyboard mode. |
| *Cannot read the Keydial* / *No permission to read the dial* | The udev rule `70-l51cc-input.rules` is missing. Reinstall the RPM (or run `install-drivers.sh`), then replug. |
| *The dial service is not running* | Health → Fix, or start the tray (`l51cc tray`). Log out and in after installing. |
| Nothing happens when I turn the dial | Check the service runs (`pgrep -af "l51cc dial"`) and that `l51cc dial --status` says *on*. To see the raw clicks, stop the service (`pkill -f "l51cc dial"`) and run `l51cc dial --dump`. |
| A key does two things | You mapped it here **and** in Plasma's Drawing Tablet page. Clear one of them. |
| The dial skips clicks or does too much | Change *Dial sensitivity* on the page, or `l51cc dial --clicks-per-step N`. |
| Wrong direction | *Reverse direction* on the page, or `l51cc dial --invert`. |
| Plasma's on-screen keyboard pops up | Unrelated to this app: System Settings → Keyboard → Virtual Keyboard → *None*. |
| Bluetooth: the keys still type letters | The service is not running or is turned off, or it cannot read the Keydial. Check the Health page, reinstall the udev rule if it says no permission, then disconnect and reconnect the Keydial. |
| Bluetooth: the dial does nothing when turned | Expected, see [Bluetooth](#bluetooth). Use the USB cable for the dial. |
| Bluetooth: it works but then stops after sleep | The K20 sleeps and reconnects by itself; the service picks it up again within a few seconds. Press a key to wake it. |
| Pen on a Huion Kamvas works but its buttons do nothing | Kamvas pads are handled by the kernel (`hid-uclogic`); map their buttons in Plasma's Drawing Tablet page. |

When reporting a problem, include the output of `l51cc doctor` and `l51cc dial --status`.

## Limits

* Only the **Keydial mini K20** is supported by this page. Other Huion tablets work through the kernel and Plasma, not through it.
* The K20's **LED brightness, sleep time and built-in dial speed** are stored inside the device and cannot be changed from Linux.
* **Per-application profiles** and Huion's **radial menu** are not implemented.
* Over USB the dial and keys do nothing while the K20 is in keyboard mode (see [Set up](#set-up)).
* Over **Bluetooth** the dial cannot rotate usefully and keys 13-15 are unconfirmed (see [Bluetooth](#bluetooth)).
