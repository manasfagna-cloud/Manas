"""Shared test plumbing: load a tool from its skill folder, run its main() in a temp folder,
capture what it prints. Offline only: the network is never touched."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import synth  # noqa: E402

TOOLS = {"scan": "india-scanner", "entry": "india-entry", "exit": "india-exit", "replay": "india-replay",
         "risk": "india-risk", "alerts": "india-alerts", "news": "india-news", "analyst": "india-analyst",
         "paper": "india-paper"}


def load(name):
    folder = os.path.join(ROOT, TOOLS[name])
    script = {"analyst": "facts"}.get(name, name)
    spec = importlib.util.spec_from_file_location("tool_" + name, os.path.join(folder, script + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _blocked(*a, **k):
    raise AssertionError("a test tried to use the network")


class ToolCase(unittest.TestCase):
    tool = None

    def setUp(self):
        self.mod = load(self.tool) if self.tool else None
        self.im = synth.im
        self.im._opener = _blocked
        self.im._tv_connect = _blocked
        self.dir = tempfile.mkdtemp(prefix="dts-india-")
        self.old = os.getcwd()
        os.chdir(self.dir)

    def tearDown(self):
        os.chdir(self.old)
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_tool(self, *argv, mod=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = (mod or self.mod).main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def put(self, name, doc):
        d = os.path.dirname(name)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(name, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return name

    def get(self, name):
        with open(name, encoding="utf-8") as fh:
            return json.load(fh)

    def demo_chart(self, upto_slot=None, name="DEMO.NS.json", symbol="DEMO.NS", **kw):
        rows = synth.demo_history(symbol=symbol, upto_slot=upto_slot, **kw)
        return self.put(name, synth.chart_doc(symbol, rows))
