#!/usr/bin/env bash
set -uo pipefail
systemctl --user disable --now ugee-m908-driver.service 2>/dev/null
rm -f "$HOME/.config/systemd/user/ugee-m908-driver.service"
systemctl --user daemon-reload
rm -f "$HOME/.local/bin/ugee-m908-driver" "$HOME/.local/bin/ugee-m908-settings"
rm -f "$HOME/.local/share/applications/ugee-m908-settings.desktop"
rm -rf "$HOME/.local/share/ugee-m908"
sudo rm -f /etc/udev/rules.d/70-ugee-m908.rules && sudo udevadm control --reload-rules
echo "Removed. Your settings are kept in ~/.config/ugee-m908 (delete it to remove them)."
