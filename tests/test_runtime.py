import unittest
import runtime_state as r

class RuntimeTests(unittest.TestCase):
    def test_invalid_session_is_not_ready(self):
        r.assistant_ready = True
        r.fail_assistant(Exception("406 AUTH_KEY_DUPLICATED"))
        self.assertFalse(r.snapshot()["assistant"])
        self.assertEqual(r.snapshot()["assistant_error"], "AUTH_KEY_DUPLICATED")
    def test_error_labels_do_not_leak_message(self):
        self.assertEqual(r.error_code(Exception("secret data")), "UNAVAILABLE")
        self.assertEqual(r.error_code(ConnectionError("private address")), "DISCONNECTED")
