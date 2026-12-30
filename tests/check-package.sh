#!/bin/sh
# SPDX-License-Identifier: MIT
set -eu
cd "$(dirname "$0")/.."
tempdir=$(mktemp -d)
trap 'rm -rf -- "$tempdir"' EXIT
version=$(awk '/^Version: / {print $2}' package/control)
deb=dist/xppen-deco-bt_${version}_all.deb
test "$(dpkg-deb -f "$deb" Version)" = "$version"
dpkg-deb -x "$deb" "$tempdir"
cmp "$tempdir/usr/bin/xppen-deco-bt" dist/Deco-Studio.pyz
cmp "$tempdir/usr/share/doc/xppen-deco-bt/copyright" LICENSE
cmp "$tempdir/usr/libexec/xppen-deco-bt/deco-link" deco-link
test "$("$tempdir/usr/bin/xppen-deco-bt" --version)" = "Deco Studio $version"
/usr/bin/python3 -m zipfile -t dist/Deco-Studio.pyz
if command -v systemd-hwdb >/dev/null; then
    mkdir -p "$tempdir/etc/udev"
    systemd-hwdb --root="$tempdir" --strict update
fi
if command -v udevadm >/dev/null && udevadm --help | grep -qw verify; then
    udevadm verify "$tempdir"/usr/lib/udev/rules.d/*.rules
fi
