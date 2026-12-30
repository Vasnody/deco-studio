#!/bin/sh
# SPDX-License-Identifier: MIT
set -eu
cd "$(dirname "$0")"
umask 022
target=${1:-"$PWD/dist"}
mkdir -p "$target"
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
version=$(awk '/^Version: / {print $2}' package/control)
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-0}

/usr/bin/python3 bundle.py "$target/Deco-Studio.pyz"
test "$("$target/Deco-Studio.pyz" --version)" = "Deco Studio $version"
install -Dm644 package/control "$root/DEBIAN/control"
for f in postinst postrm; do install -Dm755 package/"$f" "$root/DEBIAN/$f"; done
install -Dm755 "$target/Deco-Studio.pyz" "$root/usr/bin/xppen-deco-bt"
install -Dm755 deco-link "$root/usr/libexec/xppen-deco-bt/deco-link"
install -Dm644 package/*.service -t "$root/usr/lib/systemd/system"
install -Dm644 package/*.rules -t "$root/usr/lib/udev/rules.d"
install -Dm644 package/*.hwdb -t "$root/usr/lib/udev/hwdb.d"
install -Dm644 package/*.conf -t "$root/usr/share/X11/xorg.conf.d"
install -Dm644 package/*.tablet -t "$root/usr/share/libwacom"
install -Dm644 package/*.desktop -t "$root/usr/share/applications"
install -Dm644 docs/manual.ru.md -t "$root/usr/share/doc/xppen-deco-bt"
install -Dm644 LICENSE "$root/usr/share/doc/xppen-deco-bt/copyright"
chmod 755 "$root" "$root/DEBIAN"
dpkg-deb --root-owner-group --build "$root" "$target/xppen-deco-bt_${version}_all.deb"
