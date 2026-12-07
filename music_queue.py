"""
Har chat ke liye music queue aur current-playing track memory mein rakhta hai.
Bot restart hone par yeh khali ho jaata hai — jo ki theek hai, kyunki VC bhi
restart ke baad dobara se join karni padegi.
"""

# chat_id -> list of track dicts: {video_id, title, duration, thumbnail, requested_by, stream_url}
import os

_queues: dict[int, list] = {}
_video_chats: set[int] = set()
_loop: set[int] = set()


def is_looping(chat_id):
    return chat_id in _loop


def toggle_loop(chat_id):
    if chat_id in _loop:
        _loop.remove(chat_id)
        return False
    _loop.add(chat_id)
    return True


def move(chat_id, old, new):
    items = get_queue(chat_id)
    if not 1 <= old <= len(items) or not 1 <= new <= len(items):
        raise IndexError('Invalid position')
    items.insert(new - 1, items.pop(old - 1))


def reserve_video(chat_id):
    if chat_id in _video_chats or len(_video_chats) >= 2:
        return False
    _video_chats.add(chat_id)
    return True


def release_video(chat_id):
    _video_chats.discard(chat_id)


def dispose(track):
    if not track:
        return
    path = track.pop('local_path', None)
    if path:
        try:
            os.unlink(path)
        except OSError:
            pass
    if 'video_chat_id' in track:
        release_video(track['video_chat_id'])

# chat_id -> currently playing track dict (ya None)
_now_playing: dict[int, dict] = {}

# chat_id -> "playing" | "paused"
_state: dict[int, str] = {}


def get_queue(chat_id: int) -> list:
    return _queues.setdefault(chat_id, [])


def push(chat_id: int, track: dict, priority=False) -> int:
    """Queue ke end mein track daalta hai, uska position (1-indexed) return karta hai."""
    q = get_queue(chat_id)
    if priority:
        q.insert(0, track)
        return 1
    q.append(track)
    return len(q)


def pop_next(chat_id: int):
    """Queue se agla track nikaal kar deta hai, agar khali hai to None."""
    q = get_queue(chat_id)
    if not q:
        return None
    return q.pop(0)


def set_now_playing(chat_id: int, track):
    previous = _now_playing.get(chat_id)
    if previous is not track:
        dispose(previous)
    if track is None:
        _now_playing.pop(chat_id, None)
        _state.pop(chat_id, None)
    else:
        _now_playing[chat_id] = track
        _state[chat_id] = "playing"


def get_now_playing(chat_id: int):
    return _now_playing.get(chat_id)


def is_playing(chat_id: int) -> bool:
    return chat_id in _now_playing


def set_state(chat_id: int, state: str):
    _state[chat_id] = state


def get_state(chat_id: int) -> str:
    return _state.get(chat_id, "playing")


def clear(chat_id: int):
    _loop.discard(chat_id)
    for track in _queues.pop(chat_id, []):
        dispose(track)
    dispose(_now_playing.pop(chat_id, None))
    _state.pop(chat_id, None)


def counts():
    return {'playing': len(_now_playing), 'queued': sum(map(len, _queues.values())), 'local': len(_video_chats)}


def active_counts():
    return {"audio": sum(t.get("mode") != "video" for t in _now_playing.values()),
            "video": sum(t.get("mode") == "video" for t in _now_playing.values()),
            "paused": sum(_state.get(cid) == "paused" for cid in _now_playing)}
