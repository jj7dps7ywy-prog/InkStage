"""Replacing one handoff must never affect source media or a different export."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from inkstage.assets import AssetManager
from inkstage.batch_handoff import export_render_handoff
from inkstage.fs import atomic_rename, hash_file, read_json, write_json
from inkstage.handoff_store import check_handoff, delete_handoff
from inkstage.media import write_stage_png
from inkstage.workspace import Workspace, WorkspaceConflict


class HandoffStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Workspace.init(Path(tmp.name) / "demo", canvas=(160, 90))
        self.am = AssetManager(self.ws)
        for aid in ("one", "two"):
            self.am.upsert_asset({"id": aid})
        self.folder = self.ws.path("exports/batch")

    def build(self, **kwargs):
        return export_render_handoff(self.ws, batch_name="batch", **kwargs)

    def version(self):
        return check_handoff(self.ws, "batch")["handoff_revision"]

    def test_replace_and_delete_are_scoped_to_the_version_seen(self):
        self.build()
        old = self.version()
        with self.assertRaises(FileExistsError):
            self.build()
        with self.assertRaises(ValueError):
            export_render_handoff(self.ws, replace=True)
        with self.assertRaises(ValueError):
            self.build(replace="false")
        self.build(asset_ids=["two"], replace=True, expected_revision=old)
        fresh = self.version()
        self.assertNotEqual(old, fresh)
        with self.assertRaises(WorkspaceConflict):
            self.build(replace=True, expected_revision=old)
        with self.assertRaises(WorkspaceConflict):
            delete_handoff(self.ws, "batch", old)
        with self.assertRaises(ValueError):
            delete_handoff(self.ws, "batch", "")
        self.assertEqual(read_json(self.folder / "manifest.json")["asset_ids"], ["two"])
        size = sum(p.stat().st_size for p in self.folder.rglob("*") if p.is_file())
        self.assertEqual(delete_handoff(self.ws, "batch", fresh), size)
        self.assertFalse(self.folder.exists())
        self.assertEqual(len(self.am.list_assets()), 2)
        self.assertFalse(list(self.folder.parent.iterdir()))

    def test_failure_between_renames_restores_original(self):
        self.build()
        old = self.version()

        def fail_publish(src, dst):
            if src.name == "ready":
                raise PermissionError("busy")
            atomic_rename(src, dst)

        with patch("inkstage.handoff_store.atomic_rename", side_effect=fail_publish):
            with self.assertRaises(PermissionError):
                self.build(asset_ids=["two"], replace=True)
        self.assertEqual(self.version(), old)
        self.assertEqual(list(self.folder.parent.iterdir()), [self.folder])

    def test_unrecognized_files_and_other_exports_are_protected(self):
        self.build()
        old = self.version()
        notes = self.folder / "refs" / "my-notes.txt"
        notes.write_text("keep", encoding="utf-8")
        with self.assertRaises(ValueError):
            delete_handoff(self.ws, "batch", old)
        with self.assertRaises(ValueError):
            self.build(replace=True)
        self.assertEqual(notes.read_text(encoding="utf-8"), "keep")
        with self.assertRaises(ValueError):
            delete_handoff(self.ws, "../assets", old)
        for key, value in (("kind", "renpy"), ("project", "another"), ("name", "other")):
            other = self.ws.path("exports/" + key + "/manifest.json")
            data = read_json(self.folder / "manifest.json")
            write_json(other, {**data, "name": key, key: value})
            with self.assertRaises(ValueError):
                export_render_handoff(self.ws, batch_name=key, replace=True)
            self.assertTrue(other.exists())

    def test_shared_references_remain_portable_and_keep_download_names(self):
        source = write_stage_png(self.ws.path("inbox/art.png"), 160, 90)
        before = hash_file(source)
        for aid in ("one", "two"):
            self.am.set_base_ref(aid, source)
        self.build()
        html = (self.folder / "handoff.html").read_text(encoding="utf-8")
        data, _ = json.JSONDecoder().raw_decode(html.split("const DATA = ", 1)[1])
        refs = [item["references"][0] for item in data["items"]]
        self.assertEqual(len({ref["local_path"] for ref in refs}), 1)
        self.assertEqual(len({ref["download_name"] for ref in refs}), 2)
        self.assertEqual(len(list((self.folder / "refs").iterdir())), 1)
        self.assertTrue((self.folder / refs[0]["local_path"]).is_file())
        self.build(asset_ids=["two"], replace=True)
        self.assertFalse((self.folder / "whitebox_all/one.png").exists())
        copy = next((self.folder / "refs").iterdir())
        content = copy.read_bytes()
        copy.write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "已被改动"):
            delete_handoff(self.ws, "batch", self.version())
        copy.write_bytes(content)
        delete_handoff(self.ws, "batch", self.version())
        self.assertEqual(hash_file(source), before)
        self.assertTrue((self.am.asset_dir("one") / "base_ref.png").is_file())
