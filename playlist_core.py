"""Persistent, user-scoped playlist definitions. No media files or URLs are stored."""
import re
import secrets
import sys

MAX_BATCH = 100
PREVIEW_TRACKS = 12
CODE_RE = re.compile(r"[1-9][0-9]{2}")

def valid_code(code):
    return isinstance(code, str) and CODE_RE.fullmatch(code) is not None

def parse_names(raw):
    names = [name.strip() for name in raw.split(",")]
    if not 1 <= len(names) <= MAX_BATCH or any(not name or len(name) > 160 for name in names):
        raise ValueError("Enter 1–100 comma-separated song names per message (up to 160 characters each). Use /appendplaylist CODE to add more songs.")
    return names

def clean_track(track):
    item = {key: str(track.get(key) or "")[:limit] for key, limit in
            (("id", 120), ("title", 180), ("duration", 24), ("channel", 160))}
    if not item["id"] or not item["title"]:
        raise ValueError("Song is missing its catalogue ID or title.")
    return item

def _memory_headroom():
    for used_path, limit_path in (("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.max"),
                                  ("/sys/fs/cgroup/memory/memory.usage_in_bytes",
                                   "/sys/fs/cgroup/memory/memory.limit_in_bytes")):
        try:
            with open(used_path) as f: used = int(f.read())
            with open(limit_path) as f: limit = int(f.read())
            if 0 < limit < 2**60:
                # Keep capacity for FFmpeg and the bot; queue size is based on actual memory.
                return max(0, min(int(limit * .80) - used, limit - used - 64 * 1024**2))
        except (OSError, ValueError):
            continue
    return None

def queue_can_accept(tracks, headroom=None):
    # No fixed track-count cap; reserve memory for list/dict overhead and copies.
    if headroom is None:
        headroom = _memory_headroom()
    if headroom is None:
        headroom = 64 * 1024**2  # conservative per-request allocation if cgroup metrics unavailable
    needed = 0
    for track in tracks:
        needed += 2 * (sys.getsizeof(track) + sum(sys.getsizeof(k) + sys.getsizeof(v) for k,v in track.items()) + 512)
        if needed > headroom:
            return False
    return bool(tracks)


async def save_playlist(collection, owner, tracks, duplicate_error):
    if not tracks:
        raise ValueError("Invalid playlist size.")
    clean = [clean_track(track) for track in tracks]
    # Try a random permutation; Mongo's unique _id makes concurrent inserts safe.
    codes = list(range(100, 1000))
    secrets.SystemRandom().shuffle(codes)
    for number in codes:
        code = str(number)
        try:
            await collection.insert_one({"_id": f"{owner}:{code}", "owner": owner,
                                         "code": code, "tracks": clean})
            return code
        except duplicate_error:
            continue
    raise ValueError("All 900 codes are used. Delete a playlist first.")

async def get_playlist(collection, owner, code):
    if not valid_code(code):
        return None
    return await collection.find_one({"_id": f"{owner}:{code}", "owner": owner})

def preview_lines(doc):
    tracks = doc["tracks"]
    code = doc["code"]
    lines = [f"Code: {code}  •  {len(tracks)} songs"]
    lines.extend(f"{i}. {t['title'][:120]} · {t['duration'][:24]}" for i, t in enumerate(tracks[:PREVIEW_TRACKS], 1))
    if len(tracks) > PREVIEW_TRACKS:
        lines.append(f"+ {len(tracks) - PREVIEW_TRACKS} more songs")
    lines.extend([f"Play in a group: /playlist {code}", f"Add more: /appendplaylist {code} song one,song two"])
    return lines

async def append_playlist(collection, owner, code, tracks):
    if not valid_code(code) or not 1 <= len(tracks) <= MAX_BATCH:
        raise ValueError("Invalid code or batch.")
    items = [clean_track(t) for t in tracks]
    # Atomic append; MongoDB enforces its document-size limit without truncation.
    result = await collection.update_one(
        {"_id": f"{owner}:{code}", "owner": owner},
        {"$push": {"tracks": {"$each": items}}})
    return bool(result.modified_count)
