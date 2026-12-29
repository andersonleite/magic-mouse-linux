# magic-mouse-linux

Smooth, inertial scrolling for the Apple Magic Mouse on Linux (Wayland or X11),
and no more pasting by accident.

The kernel driver turns every slide of a finger into wheel steps: no dead zone,
no momentum. `magic-mouse-scroll`, a small daemon, takes scrolling over and adds

- **momentum**: the page glides on after the finger lifts and slows down; touching the surface stops it;
- **a dead zone**, larger while the mouse is moving, so shifting fingers do not scroll;
- **rest detection**: a finger lying on the surface does not scroll until it is lifted and put down again, a scroll ends when the hand starts pushing the mouse, and nothing scrolls while a button is held (dragging, selecting text);
- **a clean stop**: once the finger has stopped, the small shift of the contact as it lifts does not scroll, and there is no glide;
- **an axis lock**, speed-dependent gain and smoothing between the mouse's reports.

It reads the touches the kernel driver already reports and scrolls through a
virtual high-resolution wheel, so it works in every application. Pointer
movement and clicks stay with the kernel driver.

The installer also turns off the driver's **middle click**. The driver treats a press on
the centre strip of the mouse as the middle button, and on Linux that pastes
the last selected text into whatever was clicked. With it off the mouse has a
left and a right click, as on macOS.

## Install

    ./install.sh

Needs `python-evdev` and root once (a udev rule gives your user the mouse's
event device and `/dev/uinput`, and turns the kernel's wheel emulation off).
`./uninstall.sh` puts everything back.

To keep the middle click:

    ./install.sh --keep-middle-click

## Settings

`~/.config/magic-mouse-scroll/config.toml`, applied on save. See
`config.example.toml`; the ones to try first are `speed`, `acceleration`,
`glide`, `fling_gain`, `start_distance` and `rest_time`.

## Pointer acceleration (Hyprland)

libinput's default acceleration reaches its ceiling at speeds a hand passes
almost at once, so the pointer moves at the same rate nearly all the time.
`hyprland/pointer-acceleration.lua` is a custom curve closer to macOS: slower
when the hand is slow, for precision when arriving on a target, and faster on
long strokes. It is not installed by `install.sh`: paste it into
`~/.config/hypr/input.lua`, put in your mouse's name from `hyprctl devices`,
and adjust the four numbers at the top to taste.

## Status

Developed on a Magic Mouse 2 over Bluetooth (`004C:0269`) on Omarchy
(Hyprland) on Apple silicon. The Magic Mouse 1 and the USB-C model are matched
but untested.

Not checked yet: that the two driver settings come back by themselves after a
reboot, and the mouse reconnecting while the daemon runs.

Tests: `python3 -m unittest discover -s tests`

## Licence

MIT. See `LICENSE`.
