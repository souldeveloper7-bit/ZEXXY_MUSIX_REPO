import unittest
import music_queue as q
from dj_policy import may_control

class DJPolicyTests(unittest.TestCase):
    def test_privileged(self):
        self.assertTrue(may_control(True, True, 1, None))
    def test_requester(self):
        self.assertTrue(may_control(False, False, 1, {"requested_by_id":1}))
        self.assertFalse(may_control(False, True, 1, {"requested_by_id":1}))
    def test_other(self):
        self.assertFalse(may_control(False, False, 2, {"requested_by_id":1}))
        self.assertFalse(may_control(True, False, None, None))
    def test_replace_preserves_queue(self):
        cid=772213
        try:
            q.set_now_playing(cid, {"id":"a"})
            q.push(cid, {"id":"b"})
            q.set_now_playing(cid, {"id":"c","mode":"video"})
            self.assertEqual(q.get_now_playing(cid)["id"],"c")
            self.assertEqual(q.get_queue(cid)[0]["id"],"b")
            self.assertGreaterEqual(q.active_counts()["video"],1)
        finally:
            q.clear(cid)
