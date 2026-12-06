#!/usr/bin/env bash
# Installs the UGEE M908 driver + settings app for the current user.
# Only the udev rule needs root (you will be asked for your password).
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
share="$HOME/.local/share/ugee-m908"
bindir="$HOME/.local/bin"

echo "==> Checking dependencies"
python3 -c 'import gi; gi.require_version("Gtk","4.0"); gi.require_version("Adw","1")' 2>/dev/null || {
    echo "Missing GTK4/libadwaita Python bindings. Install them with:"
    echo "    sudo pacman -S --needed python-gobject gtk4 libadwaita"
    exit 1
}

echo "==> Installing files to $share"
rm -rf "$share"
mkdir -p "$share" "$bindir" "$HOME/.local/share/applications" "$HOME/.config/systemd/user"
cp -r "$src/ugee_m908" "$src/bin" "$share/"
find "$share" -name __pycache__ -prune -exec rm -rf {} +
ln -sf "$share/bin/ugee-m908-driver" "$bindir/ugee-m908-driver"
ln -sf "$share/bin/ugee-m908-settings" "$bindir/ugee-m908-settings"
# Launchers often don't have ~/.local/bin on PATH, so use absolute paths.
sed "s|^Exec=ugee-m908-settings|Exec=$bindir/ugee-m908-settings|" \
    "$src/data/ugee-m908-settings.desktop" > "$HOME/.local/share/applications/ugee-m908-settings.desktop"
cp "$src/data/ugee-m908-driver.service" "$HOME/.config/systemd/user/"

echo "==> Installing udev rule (needs sudo)"
if sudo install -m 644 "$src/data/70-ugee-m908.rules" /etc/udev/rules.d/70-ugee-m908.rules; then
    sudo udevadm control --reload-rules
    sudo udevadm trigger --subsystem-match=hidraw --subsystem-match=usb --subsystem-match=misc || true
else
    echo "   (skipped - the driver may not have permission to open the tablet)"
fi

if pgrep -x ugeeTabletDriver >/dev/null || pgrep -f /usr/lib/ugeeTablet/ugeeTablet >/dev/null; then
    echo "!! The vendor driver (/usr/lib/ugeeTablet) is running. It will fight"
    echo "   with this driver for the tablet - quit it / remove its autostart."
fi

echo "==> Enabling the driver service"
systemctl --user daemon-reload
systemctl --user enable ugee-m908-driver.service
systemctl --user restart ugee-m908-driver.service

echo
echo "Done. Open \"UGEE M908 Settings\" from your launcher, or run: ugee-m908-settings"
echo "Driver logs: journalctl --user -u ugee-m908-driver -f"
