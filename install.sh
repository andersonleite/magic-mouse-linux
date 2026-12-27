#!/bin/bash
# Installs magic-mouse-scroll for the current user. Needs root once, for the
# python-evdev package and the udev rules.
#
#   ./install.sh                      scrolling, and the centre-press middle click off
#   ./install.sh --keep-middle-click  scrolling only
set -e
here="$(cd "$(dirname "$0")" && pwd)"
params=/sys/module/hid_magicmouse/parameters

middle_click=off
for arg in "$@"; do
  case "$arg" in
    --keep-middle-click) middle_click=keep ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

if ! python3 -c 'import evdev' 2>/dev/null; then
  if command -v pacman >/dev/null; then sudo pacman -S --needed --noconfirm python-evdev
  elif command -v apt-get >/dev/null; then sudo apt-get install -y python3-evdev
  elif command -v dnf >/dev/null; then sudo dnf install -y python3-evdev
  else echo "Install python-evdev for your distribution, then run this again." >&2; exit 1
  fi
fi

sudo install -m 0644 "$here/udev/70-magic-mouse-scroll.rules" /etc/udev/rules.d/70-magic-mouse-scroll.rules
if [ "$middle_click" = off ]; then
  sudo install -m 0644 "$here/udev/70-magic-mouse-middle-click.rules" /etc/udev/rules.d/70-magic-mouse-middle-click.rules
elif [ -e /etc/udev/rules.d/70-magic-mouse-middle-click.rules ]; then
  sudo rm -f /etc/udev/rules.d/70-magic-mouse-middle-click.rules
fi
sudo udevadm control --reload
sudo udevadm trigger --name-match=uinput
sudo udevadm trigger --subsystem-match=input --action=change
# The same settings now, without waiting for a boot (the rules apply them at every boot).
if [ -e "$params/emulate_scroll_wheel" ]; then
  echo N | sudo tee "$params/emulate_scroll_wheel" >/dev/null || true
  if [ "$middle_click" = off ]; then
    echo N | sudo tee "$params/emulate_3button" >/dev/null || true
  else
    echo Y | sudo tee "$params/emulate_3button" >/dev/null || true
  fi
fi

install -D -m 0755 "$here/magic_mouse_scroll.py" "$HOME/.local/bin/magic-mouse-scroll"
install -D -m 0644 "$here/systemd/magic-mouse-scroll.service" "$HOME/.config/systemd/user/magic-mouse-scroll.service"
if [ ! -e "$HOME/.config/magic-mouse-scroll/config.toml" ]; then
  install -D -m 0644 "$here/config.example.toml" "$HOME/.config/magic-mouse-scroll/config.toml"
fi
systemctl --user daemon-reload
systemctl --user enable --now magic-mouse-scroll.service
echo "magic-mouse-scroll is running. Settings: ~/.config/magic-mouse-scroll/config.toml"
