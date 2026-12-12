#!/usr/bin/env python3
"""Copy common/inmarket.py into every skill folder, so each folder works on its own when it is
copied to ~/.claude/skills/. Run after editing common/inmarket.py; tests/test_repo.py checks it."""

import glob
import os
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "common", "inmarket.py")


def skill_dirs():
    return sorted(d for d in glob.glob(os.path.join(ROOT, "india-*")) if os.path.isdir(d))


def main():
    for d in skill_dirs():
        shutil.copyfile(SRC, os.path.join(d, "inmarket.py"))
        print("synced %s/inmarket.py" % os.path.basename(d))


if __name__ == "__main__":
    main()
