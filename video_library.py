"""Owner-managed catalogue of Telegram media the owner has rights to stream."""
MAX_BYTES = 20 * 1024 * 1024
MAX_SECONDS = 600

def title_key(title):
    key = " ".join(str(title).split()).casefold()
    if not 1 <= len(key) <= 100:
        raise ValueError("Enter a video title of 1 to 100 characters.")
    return key

def media_entry(media, title):
    key = title_key(title)
    size = getattr(media, "file_size", None)
    seconds = getattr(media, "duration", None)
    if not size or not 0 < size <= MAX_BYTES:
        raise ValueError("Media limit: 20 MB.")
    if not seconds or not 0 < seconds <= MAX_SECONDS:
        raise ValueError("Media duration limit: 10 minutes.")
    return {"_id": key, "title": " ".join(str(title).split()), "file_id": media.file_id,
            "unique_id": media.file_unique_id, "duration": int(seconds), "size": int(size)}
