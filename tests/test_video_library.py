import unittest
from types import SimpleNamespace
from video_library import title_key, media_entry, MAX_BYTES

class LibraryTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(title_key("  Song   NAME "), "song name")
    def test_entry(self):
        v = SimpleNamespace(file_size=1024,duration=30,file_id="id",file_unique_id="unique")
        self.assertEqual(media_entry(v,"Song")["_id"],"song")
    def test_limits(self):
        for size, duration in ((MAX_BYTES+1,30),(100,601),(0,30),(100,0)):
            with self.assertRaises(ValueError):
                media_entry(SimpleNamespace(file_size=size,duration=duration),"Song")
    def test_invalid_name(self):
        for s in (" ", "x"*101):
            with self.assertRaises(ValueError):
                title_key(s)
