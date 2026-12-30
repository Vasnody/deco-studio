# Deco Studio on Linux Mint

Configure the **XP-Pen Deco Pro MW (Gen 2)** (MT0962B) over Bluetooth. The app is in Russian. Pen settings require Cinnamon on X11. Wayland supports diagnostics only.

## Install

Choose **Code → Download ZIP** on GitHub. Extract the archive and open a terminal in the folder containing `build.sh`.

```sh
sudo apt install python3 python3-gi dpkg-dev
sh build.sh
sudo apt install ./dist/xppen-deco-bt_2.1.0_all.deb
```

Reconnect the tablet over Bluetooth. Open **XP-Pen Bluetooth · Deco Studio** in the Mint menu. If the pen is missing, sign back into X11 and run `xppen-deco-bt --status`.

## Set up the pen

| Tab | What to do |
| --- | --- |
| Область | Choose a monitor. Select **Пропорции экрана** to preserve shapes. |
| Нажим | Adjust the pressure curve and try a few strokes. |
| Кнопки и ввод | Assign shortcuts to the pen buttons or enable mouse mode. |
| Профили | Save settings for each app. Background mode is optional. |
| Bluetooth | Check the connection, reconnect or request a different interval. |

Press **Применить** (Ctrl+S) to save or **Отменить** to discard changes.

Run the app without `sudo`. Changing the Bluetooth interval requires approval. Saving it stores the tablet address in a root-only file.

## Uninstall

Turn off background mode under **Профили**, apply and close the app. Run `sudo apt purge xppen-deco-bt` and reconnect. This keeps your profiles and any separate local installation.
