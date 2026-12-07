import unittest
from studio_utils import ChoiceCache, is_catalogue
import music_queue as q

class StudioTests(unittest.TestCase):
    def test_choice_owner_and_chat(self):
        c = ChoiceCache()
        k = c.put(1, 2, [{"id":"a"}])
        self.assertIsNone(c.take(k, 1, 3, 0))
        self.assertIsNone(c.take(k, 2, 2, 0))
        self.assertEqual(c.take(k, 1, 2, 0), {"id":"a"})
        self.assertIsNone(c.take(k, 1, 2, 0))
    def test_expired_and_bounded(self):
        clock = [0]
        c = ChoiceCache(ttl=10, capacity=2, clock=lambda:clock[0])
        k = c.put(1,2,[{}])
        c.put(1,2,[{}])
        c.put(1,2,[{}])
        self.assertIsNone(c.take(k,1,2,0))
        clock[0] = 11
        c.prune()
        self.assertEqual(len(c.items),0)
    def test_priority(self):
        cid = 993011
        try:
            q.push(cid, {"id":"a"})
            self.assertEqual(q.push(cid, {"id":"b"}, priority=True),1)
            self.assertEqual(q.pop_next(cid)["id"],"b")
        finally:
            q.clear(cid)
    def test_local_not_catalogue(self):
        self.assertFalse(is_catalogue({"mode":"local_audio"}))
        self.assertFalse(is_catalogue({"mode":"video"}))
        self.assertTrue(is_catalogue({"id":"a"}))
