"""The pack as a whole: one shared module, valid skill files, and no code that can place an order."""

import filecmp
import json
import os
import re
import subprocess
import sys
import unittest

from helpers import ROOT, TOOLS

SKILLS = sorted(TOOLS.values())
ORDER_WORDS = re.compile(r"place_order|submit_order|placeOrder|kiteconnect|smartapi|order_place|/orders\b|"
                         r"api\.kite\.trade|upstox|dhan|angelone|fyers|alpaca|ibkr", re.I)


def files(ext):
    for d in SKILLS + ["common", "tools"]:
        folder = os.path.join(ROOT, d)
        for name in sorted(os.listdir(folder)):
            if name.endswith(ext):
                yield os.path.join(folder, name)


class Repo(unittest.TestCase):
    def test_shared_module_is_in_sync(self):
        src = os.path.join(ROOT, "common", "inmarket.py")
        for d in SKILLS:
            self.assertTrue(filecmp.cmp(src, os.path.join(ROOT, d, "inmarket.py"), shallow=False),
                            "%s/inmarket.py differs: run python3 tools/sync_common.py" % d)

    def test_skill_frontmatter(self):
        for d in SKILLS:
            with open(os.path.join(ROOT, d, "SKILL.md"), encoding="utf-8") as fh:
                text = fh.read()
            m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
            self.assertIsNotNone(m, d)
            head = m.group(1)
            self.assertRegex(head, r"(?m)^name: %s$" % re.escape(d))
            self.assertRegex(head, r"(?m)^description: ")
            self.assertRegex(head, r"(?m)^argument-hint: ")
            self.assertIn("${CLAUDE_SKILL_DIR}", text)

    def test_no_broker_or_order_code(self):
        for path in list(files(".py")) + list(files(".md")) + list(files(".json")):
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIsNone(ORDER_WORDS.search(text), "%s mentions %s" % (path, ORDER_WORDS.search(text)))

    def test_only_known_hosts(self):
        allowed = {"data.tradingview.com", "www.tradingview.com", "priceapi.moneycontrol.com", "www.moneycontrol.com", "api.tickertape.in", "quotes-api.tickertape.in", "www.tickertape.in", "archives.nseindia.com",
                   "nsearchives.nseindia.com", "www.niftyindices.com", "niftyindices.com", "www.nseindia.com",
                   "www.nseindia.in", "api.bseindia.com", "www.bseindia.com", "feeds.finance.yahoo.com",
                   "news.google.com"}
        for path in files(".py"):
            with open(path, encoding="utf-8") as fh:
                for host in re.findall(r"https?://([a-z0-9.\-]+)", fh.read()):
                    self.assertIn(host, allowed, "%s talks to %s" % (path, host))

    def test_json_examples_parse(self):
        for path in files(".json"):
            with open(path, encoding="utf-8") as fh:
                json.load(fh)

    def test_plugin_manifest(self):
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            plugin = json.load(fh)
        self.assertEqual(plugin["name"], "day-trader-skill-india")

class EveryHelpPage(unittest.TestCase):
    """--help on every tool and subcommand: argparse reads a bare % in a help text as a format
    and crashes, which no other test reaches."""

    def test_help_pages(self):
        for name, folder in sorted(TOOLS.items()):
            path = os.path.join(ROOT, folder, {"analyst": "facts"}.get(name, name) + ".py")
            top = subprocess.run([sys.executable, "-I", path, "--help"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace")
            self.assertEqual(top.returncode, 0, "%s --help: %s" % (name, top.stderr[-300:]))
            m = re.search(r"\{([a-z,]+)\}", top.stdout)
            for sub in (m.group(1).split(",") if m else []):
                r = subprocess.run([sys.executable, "-I", path, sub, "--help"], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace")
                self.assertEqual(r.returncode, 0, "%s %s --help: %s" % (name, sub, r.stderr[-300:]))


if __name__ == "__main__":
    unittest.main()
