#!/usr/bin/env python3
"""Embed a software license agreement in a compressed macOS disk image.

Adapted from the Rez-based DMG license script by Jared Hobbs.
Copyright (C) 2011-2019 Jared Hobbs

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
"""

import argparse
from pathlib import Path
import plistlib
import struct
import subprocess
import tempfile


def resource(resource_id, name, data):
    return {
        "Attributes": "0x0000",
        "Data": data,
        "ID": str(resource_id),
        "Name": name,
    }


def english_buttons(instructions):
    strings = ("English", "Agree", "Disagree", "Print", "Save...", instructions)
    encoded = [s.encode("ascii") for s in strings]
    return struct.pack(">H", len(encoded)) + b"".join(
        bytes([len(s)]) + s for s in encoded
    )


def license_resources(license_path):
    license_path = Path(license_path)
    contents = license_path.read_bytes()
    if not contents:
        raise ValueError("The license file is empty")
    kind = "RTF " if license_path.suffix.lower() == ".rtf" else "TEXT"
    if kind == "TEXT":
        contents.decode("ascii")
    resources = {
        "TMPL": [resource(128, "LPic", bytes.fromhex("""
            1344 6566 6175 6C74 204C 616E 6775 6167
            6520 4944 4457 5244 0543 6F75 6E74 4F43
            4E54 042A 2A2A 2A4C 5354 430B 7379 7320
            6C61 6E67 2049 4444 5752 441E 6C6F 6361
            6C20 7265 7320 4944 2028 6F66 6673 6574
            2066 726F 6D20 3530 3030 4457 5244 1032
            2D62 7974 6520 6C61 6E67 7561 6765 3F44
            5752 4404 2A2A 2A2A 4C53 5445
        """))],
        "LPic": [resource(5000, "", bytes.fromhex(
            "0000 0002 0000 0000 0000 0000 0004 0000"
        ))],
        "STR#": [
            resource(5000, "English buttons", english_buttons(
                'If you agree with the terms of this license, click "Agree" '
                'to access the software.  If you do not agree, press "Disagree."'
            )),
            resource(5002, "English", english_buttons(
                'If you agree with the terms of this license, press "Agree" '
                'to install the software.  If you do not agree, press "Disagree."'
            )),
        ],
        kind: [resource(5000, "English", contents)],
    }
    # Preserve the original script's text styles when the offsets are valid.
    if kind == "TEXT" and len(contents) > 42:
        resources["styl"] = [resource(5000, "English", bytes.fromhex("""
            0003 0000 0000 000C 0009 0014 0000 0000
            0000 0000 0000 0000 0027 000C 0009 0014
            0100 0000 0000 0000 0000 0000 002A 000C
            0009 0014 0000 0000 0000 0000 0000
        """))]
    return resources


def attach_license(dmg_path, license_path):
    """Write and read back UDIF resources; raise on any attachment failure."""
    dmg_path = Path(dmg_path)
    if not dmg_path.is_file():
        raise FileNotFoundError(dmg_path)
    resources = license_resources(license_path)
    # Big Sur removed hdiutil flatten/unflatten. udifrez accepts the same
    # resource data as an XML plist, without Xcode or Rez.
    with tempfile.TemporaryDirectory(prefix="wordstudy-dmg-license-") as temp:
        resource_path = Path(temp) / "license.plist"
        with resource_path.open("wb") as stream:
            plistlib.dump(resources, stream)
        subprocess.run(
            ["hdiutil", "udifrez", str(dmg_path), "-xml", str(resource_path)],
            check=True,
        )
    output = subprocess.check_output(
        ["hdiutil", "udifderez", "-xml", str(dmg_path)]
    )
    embedded = plistlib.loads(output)
    # The resource dictionaries can be wrapped in a UDIF resource-fork.
    embedded = embedded.get("resource-fork", embedded)
    for kind, items in resources.items():
        for item in items:
            if not any(
                str(actual.get("ID")) == item["ID"]
                and actual.get("Data") == item["Data"]
                for actual in embedded.get(kind, [])
            ):
                raise RuntimeError(f"Missing or altered DMG resource: {kind} {item['ID']}")
    print(f"Verified license attached to {dmg_path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("dmg_file", type=Path, help="Compressed disk image")
    parser.add_argument("license_file", type=Path, help="ASCII text or .rtf license")
    args = parser.parse_args()
    try:
        attach_license(args.dmg_file, args.license_file)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"DMG license attachment failed: {error}\n")


if __name__ == "__main__":
    main()
