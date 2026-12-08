"""Persistent, user-scoped playlist definitions. No media files or URLs are stored."""
import re
import secrets

MAX_TRACKS = 1000
MAX_BATCH = 100
MAX_QUEUE = 1000
PREVIEW_TRACKS = 12
CODE_RE = re.compile(r"[1-9][0-9]{2}")

def valid_code(code):
    return isinstance(code, str) and CODE_RE.fullmatch(code) is not None

def parse_names(raw):
    names = [name.strip() for name in raw.split(",")]
    if not 1 <= len(names) <= MAX_BATCH or any(not name or len(name) > 160 for name in names):
        raise ValueError("Enter 1–100 comma-separated song names per message (up to 160 characters each). Use /appendplaylist CODE to reach 1000.")
    return names

def clean_track(track):
    item = {key: str(track.get(key) or "")[:limit] for key, limit in
            (("id", 120), ("title", 180), ("duration", 24), ("channel", 160))}
    if not item["id"] or not item["title"]:
        raise ValueError("Song is missing its catalogue ID or title.")
    return item

def available_slots(playing, queued):
    return max(0, MAX_QUEUE - queued + (0 if playing else 1))

async def save_playlist(collection, owner, tracks, duplicate_error):
    if not 1 <= len(tracks) <= MAX_TRACKS:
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
    lines = [f"Code: {code}  •  {len(tracks)}/{MAX_TRACKS} songs"]
    lines.extend(f"{i}. {t['title'][:120]} · {t['duration'][:24]}" for i, t in enumerate(tracks[:PREVIEW_TRACKS], 1))
    if len(tracks) > PREVIEW_TRACKS:
        lines.append(f"+ {len(tracks) - PREVIEW_TRACKS} more songs")
    lines.extend([f"Play in a group: /playlist {code}", f"Add more: /appendplaylist {code} song one,song two"])
    return lines

async def append_playlist(collection, owner, code, tracks):
    if not valid_code(code) or not 1 <= len(tracks) <= MAX_BATCH:
        raise ValueError("Invalid code or batch.")
    items = [clean_track(t) for t in tracks]
    # One atomic conditional Mongo update; concurrent requests cannot exceed 1000.
    result = await collection.update_one(
        {"_id": f"{owner}:{code}", "owner": owner,
         "$expr": {"$lte": [{"$size": "$tracks"}, MAX_TRACKS - len(items)]}},
        {"$push": {"tracks": {"$each": items}}})
    return bool(result.modified_count)
