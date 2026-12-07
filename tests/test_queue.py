import os
import tempfile
import unittest
import music_queue as q

class QueueTests(unittest.TestCase):
    def setUp(self):
        q.clear(101)
        q.clear(102)
    def tearDown(self):
        q.clear(101)
        q.clear(102)
        q.release_video(101)
        q.release_video(102)
        q.release_video(103)
    def test_queue_order_and_isolation(self):
        self.assertEqual(q.push(101, {"id": "a"}), 1)
        self.assertEqual(q.push(101, {"id": "b"}), 2)
        self.assertIsNone(q.pop_next(102))
        self.assertEqual(q.pop_next(101)["id"], "a")
        self.assertEqual(q.pop_next(101)["id"], "b")
    def test_video_capacity(self):
        self.assertTrue(q.reserve_video(101))
        self.assertTrue(q.reserve_video(102))
        self.assertFalse(q.reserve_video(103))
        q.release_video(101)
        self.assertTrue(q.reserve_video(103))
    def test_local_cleanup(self):
        fd, path = tempfile.mkstemp()
        os.close(fd)
        q.reserve_video(101)
        q.set_now_playing(101, {"local_path": path, "video_chat_id": 101})
        q.clear(101)
        self.assertFalse(os.path.exists(path))
        self.assertTrue(q.reserve_video(101))

    def test_move_and_loop(self):
        q.push(101, {"id": "a"})
        q.push(101, {"id": "b"})
        q.move(101, 2, 1)
        self.assertEqual(q.pop_next(101)["id"], "b")
        with self.assertRaises(IndexError):
            q.move(101, 0, 1)
        self.assertTrue(q.toggle_loop(101))
        self.assertFalse(q.is_looping(102))
        q.clear(101)
        self.assertFalse(q.is_looping(101))
