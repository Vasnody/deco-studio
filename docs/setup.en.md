# Deco Studio on Linux Mint

Deco Studio configures the Bluetooth version of the XP-Pen Deco Pro MW (Gen 2), model MT0962B, HID ID `0005:28bd:0942`. The control panel is in Russian. Use Cinnamon on X11 for input changes. Wayland only supports Bluetooth diagnostics.

## Build and install

Run these commands from the source directory. Inspect the files in `package/` before installing system rules.

```sh
sudo apt install python3 python3-gi dpkg-dev
./build.sh
sudo apt install ./dist/xppen-deco-bt_2.1.0_all.deb
```

Pair the tablet in Bluetooth settings. Reconnect after installation and sign back into X11 if needed. Start `xppen-deco-bt` as a regular user. Use `xppen-deco-bt --status` to check detection.

| Tab | Function |
| --- | --- |
| Область | Monitor, screen crop, tablet area, aspect ratio and rotation |
| Нажим | Pen pressure, test strokes, eraser preset and contact threshold |
| Кнопки и ввод | Side buttons, shortcuts, filters and relative mode |
| Профили | Save, copy, export, import and switch by X11 window class |
| Bluetooth | Diagnostics, reconnect and optional LE interval requests |

**Применить** applies the edited settings. **Отменить** discards the draft. The desktop uses its system X11 Wacom driver for input. The BLE interval helper uses elevated privileges only when requested. An optional saved interval stores the tablet address in a root-only file.

## Remove

Turn off background mode in the Profiles tab, apply and close the window. Run `sudo apt purge xppen-deco-bt` and reconnect the tablet. Personal profiles remain under `~/.config/xppen-deco-bt/`. If you installed a separate user-local executable, the system package manager does not manage that copy.
