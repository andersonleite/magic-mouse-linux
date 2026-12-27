#!/bin/bash
# Removes magic-mouse-scroll and gives scrolling and the middle click back to the kernel driver.
systemctl --user disable --now magic-mouse-scroll.service 2>/dev/null
rm -f "$HOME/.config/systemd/user/magic-mouse-scroll.service" "$HOME/.local/bin/magic-mouse-scroll"
systemctl --user daemon-reload
sudo rm -f /etc/udev/rules.d/70-magic-mouse-scroll.rules /etc/udev/rules.d/70-magic-mouse-middle-click.rules
sudo udevadm control --reload
params=/sys/module/hid_magicmouse/parameters
if [ -e "$params/emulate_scroll_wheel" ]; then
  echo Y | sudo tee "$params/emulate_scroll_wheel" "$params/emulate_3button" >/dev/null
fi
echo "Removed. Your settings stay in ~/.config/magic-mouse-scroll (delete them if you like)."
