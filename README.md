# UGEE M908 for Linux

> Unofficial: this project is not affiliated with or endorsed by UGEE.

An unofficial driver and settings app for the UGEE M908 drawing tablet. It works on Wayland (tested with Hyprland) and on X11.

* **Pen:** set the pressure curve, the activation threshold, and the force needed for full pressure. A test canvas lets you try the result.
* **Pen buttons:** each button can be a mouse click, a keyboard shortcut, a native stylus button, an eraser toggle, eraser-while-held, or a command.
* **Express keys (8):** each key can be any keyboard shortcut (held while you hold the key), a mouse button or scroll, a command, or "next dial function".
* **Dial:** you can define any number of functions, each with its own clockwise and counter-clockwise action. The defaults are scroll, zoom, brush size and volume. One express key cycles through them, with an optional notification.
* **Mapping:** choose a monitor (Hyprland), an orientation (including left-handed), and an active area that you drag on screen. "Match monitor shape" keeps circles round.

Changes apply immediately, with no Apply button. The settings are saved in `~/.config/ugee-m908/config.json`.

## Install

```sh
./install.sh
```

The script installs to `~/.local`. It also adds a udev rule, which needs sudo, and enables a systemd user service called `ugee-m908-driver`. To use the app, open **UGEE M908 Settings** from your launcher, or run `ugee-m908-settings`.

You need `python-gobject`, `gtk4` and `libadwaita`. CachyOS already has them. To remove everything, run `./uninstall.sh`.

**Don't run the vendor's Linux driver (`/usr/lib/ugeeTablet`) at the same time.** Both drivers would compete for the tablet.

## How it works

I recovered the protocol from the vendor's own driver (`libHUDriver.so` and `ugeeTabletDriver`):

1. The M908 is USB `28bd:2902`. On vendor interface 2, the driver writes output report `02 b0 04 00`. This switches the tablet into raw mode.
2. It reads USB string descriptor 100 to get the tablet's maximum X, Y and pressure values and its resolution.
3. It decodes raw reports with ID `0x02`:
   * Pen reports have status byte `0xA0 | tip | btn1<<1 | btn2<<2`, or `0xC0` when the pen leaves.
   * Key reports start with `0xF0`, followed by the key bitmap. Byte 7 holds the dial step.
4. It sends output through two virtual uinput devices, **UGEE M908 Pen** and **UGEE M908 Buttons**. It also grabs the kernel's own event nodes for the tablet, so you don't get every event twice.
5. On Hyprland it sets `input:tablet:output` through `hyprctl eval`. It reapplies this whenever the Hyprland config reloads.

## Troubleshooting

```sh
journalctl --user -u ugee-m908-driver -f             # driver log
systemctl --user stop ugee-m908-driver
ugee-m908-driver --debug                             # print every raw report
```

* **Dial turns the wrong way:** turn on Dial → "Reverse direction".
* **Pen buttons 1 and 2 are swapped:** swap their actions on the Pen page.
* **"permission denied" message:** run `install.sh` again, or replug the tablet so the udev rule applies.

## Development

Run the tests from the repository root:

```sh
python3 -m unittest discover -s tests -t .
```

The tests need only the Python standard library. They use fake devices, so they never touch the tablet, `/dev/uinput` or your desktop. The settings-window tests also need GTK4, libadwaita and a display; without those they are skipped.

To run straight from a checkout without installing:

```sh
bin/ugee-m908-settings
bin/ugee-m908-driver --debug
```

## License

MIT. See [LICENSE](LICENSE).
