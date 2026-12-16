"""Tests for workspace initialization, path sandboxing, inbox, and hot-sync revision."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from inkstage.fs import safe_rmtree
from inkstage.media import write_stage_png
from inkstage.workspace import Workspace


class WorkspaceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = Path(tempfile.mkdtemp(prefix=".inkstage-test-ws-"))

    def tearDown(self) -> None:
        safe_rmtree(self.scratch)

    def test_init_sandbox_revision_and_inbox(self) -> None:
        proj_dir = self.scratch / "my-novel"
        ws = Workspace.init(proj_dir, title="测试视觉小说", canvas=(1280, 720), fps=24)
        self.assertEqual(ws.id, "my-novel")
        self.assertEqual((ws.width, ws.height), (1280, 720))

        # Path traversal must be rejected
        with self.assertRaises(ValueError):
            ws.path("../outside.txt")

        rev1 = ws.compute_revision()
        ws.write_manuscript("ch01.md", "# 第一章\n雨一直下。")
        rev2 = ws.compute_revision()
        self.assertNotEqual(rev1, rev2)
        self.assertEqual(len(ws.list_manuscripts()), 1)
        self.assertIn("雨一直下", ws.read_manuscript("ch01.md"))

        # Inbox discovery & hidden file protection
        write_stage_png(ws.path("inbox/candidate_a.png"), 640, 360)
        (ws.root / "inbox" / ".hidden.png").write_bytes(b"ignore")
        inbox = ws.scan_inbox()
        self.assertEqual(len(inbox), 1)
        self.assertEqual(inbox[0]["name"], "candidate_a.png")
        self.assertEqual(inbox[0]["kind"], "image")

        with self.assertRaises(FileNotFoundError):
            ws.resolve_inbox_file(".hidden.png")

        doc = ws.doctor()
        self.assertTrue(doc["ok"])


if __name__ == "__main__":
    unittest.main()
