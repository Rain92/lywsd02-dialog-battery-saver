#!/usr/bin/env python3
"""Builds the installation page: one HTML file with the changes, without Xiaomi's code. Needs `pip install bleak` for update.py.

  installer.py BACKUP.bin [BACKUP_OF_ANOTHER_BUILD.bin] OUT.html
"""
import base64, json, sys
from pathlib import Path
import patch, update


def page(*apps):
    packages = {"version": int(patch.VERSION[2:])}
    for name, summer in (("plain", False), ("summer", True)):      # the page takes the one for the time zone of the visitor
        variants = [(app, *patch.build(app, summer=summer)[1:]) for app in apps]
        packages[name] = base64.b64encode(update.package(patch.starter(variants)[0])).decode()
    before, rest = (patch.HERE / "installer.html").read_text().split("/*PACKAGES*/")
    return before + json.dumps(packages) + rest.split("/**/", 1)[1]


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        raise SystemExit(__doc__)
    out = Path(sys.argv[-1]); text = page(*map(patch.stock, sys.argv[1:-1]))
    out.parent.mkdir(parents=True, exist_ok=True); out.write_text(text); print(f"{out}: {len(text)} bytes")
