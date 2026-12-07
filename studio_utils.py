"""Bounded short-lived choices; no credentials or media URLs in callback data."""
import secrets
import time

def is_catalogue(track):
    return not track.get("local_path") and track.get("mode") not in ("video", "local_audio")

class ChoiceCache:
    def __init__(self, ttl=180, capacity=256, clock=time.monotonic):
        self.ttl, self.capacity, self.clock = ttl, capacity, clock
        self.items = {}
    def prune(self):
        now = self.clock()
        for key, value in list(self.items.items()):
            if value[0] <= now:
                self.items.pop(key, None)
    def put(self, chat_id, user_id, tracks):
        self.prune()
        while len(self.items) >= self.capacity:
            self.items.pop(next(iter(self.items)))
        key = secrets.token_hex(8)
        self.items[key] = (self.clock()+self.ttl, chat_id, user_id, list(tracks[:8]))
        return key
    def take(self, key, chat_id, user_id, index):
        self.prune()
        item = self.items.get(key)
        if not item or item[1:3] != (chat_id, user_id) or not 0 <= index < len(item[3]):
            return None
        self.items.pop(key)
        return dict(item[3][index])
