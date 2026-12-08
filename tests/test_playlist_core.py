import unittest
from playlist_core import parse_names, valid_code, clean_track, available_slots, save_playlist, get_playlist

class Duplicate(Exception): pass
class FakeCollection:
    def __init__(self): self.docs = {}
    async def insert_one(self, doc):
        if doc["_id"] in self.docs: raise Duplicate()
        self.docs[doc["_id"]] = doc
    async def find_one(self, query):
        doc = self.docs.get(query["_id"])
        return doc if doc and doc["owner"] == query["owner"] else None

class PlaylistTests(unittest.IsolatedAsyncioTestCase):
    def test_parse_and_bounds(self):
        self.assertEqual(parse_names("one, two,three"), ["one","two","three"])
        for raw in ("", "a,,b", ",".join(["x"]*16), "x"*161):
            with self.assertRaises(ValueError): parse_names(raw)
    def test_codes(self):
        for x in ("100","999"): self.assertTrue(valid_code(x))
        for x in ("000","99","1000","abc","１２３",None): self.assertFalse(valid_code(x))
    def test_capacity(self):
        self.assertEqual(available_slots(True, 28), 2)
        self.assertEqual(available_slots(False, 0), 31)
        self.assertEqual(available_slots(True, 30), 0)
    def test_metadata_only(self):
        t = clean_track({"id":"a","title":"one","stream_url":"https://example.org","duration":"3:00"})
        self.assertNotIn("stream_url", t)
    async def test_save_and_isolation(self):
        col = FakeCollection()
        tracks = [{"id":"a","title":"one"},{"id":"b","title":"two"}]
        first = await save_playlist(col, 1, tracks, Duplicate)
        second = await save_playlist(col, 1, tracks, Duplicate)
        self.assertNotEqual(first, second)
        self.assertEqual([t["id"] for t in (await get_playlist(col, 1, first))["tracks"]], ["a","b"])
        self.assertIsNone(await get_playlist(col, 2, first))
