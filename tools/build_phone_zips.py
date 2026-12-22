#!/usr/bin/env python3
"""Zip each skill for upload to claude.ai (Settings > Capabilities > Skills), which is how the
skills reach the phone app. Writes phone-skills/<skill>.zip, each holding <skill>/SKILL.md and the
skill's own files. Zips are not tracked by git: run this after any change, then upload again."""

import glob
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "phone-skills")
SKIP_DIRS = {"__pycache__"}
SKIP_EXT = (".pyc", ".tmp")
MAX_DESCRIPTION = 1024          # claude.ai refuses a skill whose description is longer


def description(skill_md):
    """The folded `description: >-` text of a SKILL.md, as one line."""
    text = open(skill_md, encoding="utf-8").read()
    m = re.search(r"^description:\s*>-?\s*\n((?:[ \t]+.*\n?)+)", text, re.M)
    if m:
        return " ".join(line.strip() for line in m.group(1).splitlines())
    m = re.search(r"^description:\s*(.+)$", text, re.M)
    return m.group(1).strip() if m else ""


def build(skill_dir):
    name = os.path.basename(skill_dir)
    path = os.path.join(OUT, name + ".zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for here, dirs, files in os.walk(skill_dir):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for f in sorted(files):
                if f.endswith(SKIP_EXT):
                    continue
                full = os.path.join(here, f)
                z.write(full, os.path.join(name, os.path.relpath(full, skill_dir)).replace(os.sep, "/"))
    return path


def main():
    os.makedirs(OUT, exist_ok=True)
    problems = 0
    for d in sorted(glob.glob(os.path.join(ROOT, "india-*"))):
        md = os.path.join(d, "SKILL.md")
        if not os.path.isfile(md):
            continue
        n = len(description(md))
        if n > MAX_DESCRIPTION:
            print("%s: description is %d characters, over claude.ai's %d" % (os.path.basename(d), n, MAX_DESCRIPTION))
            problems += 1
            continue
        path = build(d)
        print("%-24s %6d bytes  (description %d chars)" % (os.path.relpath(path, ROOT), os.path.getsize(path), n))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
