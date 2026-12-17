import unittest
from playlist_core import parse_names, valid_code, clean_track, queue_can_accept, save_playlist, get_playlist, append_playlist, preview_lines

class Duplicate(Exception): pass
class FakeCollection:
    def __init__(self): self.docs = {}
    async def insert_one(self, doc):
        if doc["_id"] in self.docs: raise Duplicate()
        self.docs[doc["_id"]] = doc
    async def update_one(self, query, update):
        doc = self.docs.get(query["_id"])
        ok = bool(doc and doc["owner"] == query["owner"])
        if ok: doc["tracks"].extend(update["$push"]["tracks"]["$each"])
        return type("Result", (), {"modified_count": int(ok)})()
    async def find_one(self, query):
        doc = self.docs.get(query["_id"])
        return doc if doc and doc["owner"] == query["owner"] else None

class PlaylistTests(unittest.IsolatedAsyncioTestCase):
    def test_parse_and_bounds(self):
        self.assertEqual(parse_names("one, two,three"), ["one","two","three"])
        for raw in ("", "a,,b", ",".join(["x"]*101), "x"*161):
            with self.assertRaises(ValueError): parse_names(raw)
    def test_codes(self):
        for x in ("100","999"): self.assertTrue(valid_code(x))
        for x in ("000","99","1000","abc","１２３",None): self.assertFalse(valid_code(x))
    def test_capacity(self):
        track = {"id":"a","title":"one"}
        self.assertTrue(queue_can_accept([track]*2500, headroom=64*1024**2))
        self.assertFalse(queue_can_accept([track]*2500, headroom=1024))
        self.assertFalse(queue_can_accept([], headroom=64*1024**2))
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

    async def test_large_playlist_and_atomic_append(self):
        col = FakeCollection()
        track = {"id":"a","title":"one","duration":"3:00"}
        code = await save_playlist(col, 1, [track]*900, Duplicate)
        self.assertFalse(await append_playlist(col, 2, code, [track]))
        self.assertTrue(await append_playlist(col, 1, code, [track]*100))
        self.assertTrue(await append_playlist(col, 1, code, [track]))
        doc = await get_playlist(col, 1, code)
        self.assertEqual(len(doc["tracks"]), 1001)
        self.assertLess(len("\n".join(preview_lines(doc))), 4096)
        self.assertTrue(queue_can_accept(doc["tracks"], headroom=64*1024**2))
        larger = await save_playlist(col, 1, [track]*2500, Duplicate)
        self.assertEqual(len((await get_playlist(col, 1, larger))["tracks"]), 2500)
    def test_45_song_command(self):
        self.assertEqual(len(parse_names(",".join(["Song"]*45))), 45)
