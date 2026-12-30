#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Build a Python zipapp. The OS supplies GTK, Xlib and BlueZ."""

import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCES = (
    "deco_bt.py",
    "mapping.py",
    "profiles.py",
    "runtime.py",
    "studio_ui.py",
    "widgets.py",
    "LICENSE",
)


def bundle(output):
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("wb") as stream:
        stream.write(b"#!/usr/bin/python3\n")
        with zipfile.ZipFile(stream, "w") as archive:

            def add(name, payload):
                # Fixed timestamps allow byte-for-byte comparisons across clean builds.
                info = zipfile.ZipInfo(name)
                info.external_attr = 0o100644 << 16
                archive.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED)

            add("__main__.py", b"import sys\nfrom deco_bt import entry\nsys.exit(entry())\n")
            for src in SOURCES:
                add(src, (ROOT / src).read_bytes())
    output.chmod(0o755)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    bundle(parser.parse_args().output)
