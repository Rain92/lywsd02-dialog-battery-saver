#!/usr/bin/env python3
"""Builds the installation page: one HTML file with the changes, without Xiaomi's code. Needs `pip install bleak` for update.py.

  installer.py BACKUP.bin OUT.html
"""
import base64, json, sys
from pathlib import Path
import patch, update


def page(app):
    packages = {"version": int(patch.VERSION[2:])}
    for name, summer in (("plain", False), ("summer", True)):      # the page takes the one for the time zone of the visitor
        _, changes, sym = patch.build(app, summer=summer)
        packages[name] = base64.b64encode(update.package(patch.starter(app, changes, sym)[0])).decode()
    before, rest = (patch.HERE / "installer.html").read_text().split("/*PACKAGES*/")
    return before + json.dumps(packages) + rest.split("/**/", 1)[1]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    text = page(patch.stock(sys.argv[1]))
    Path(sys.argv[2]).parent.mkdir(parents=True, exist_ok=True)
    Path(sys.argv[2]).write_text(text)
    print(f"{sys.argv[2]}: {len(text)} bytes")
