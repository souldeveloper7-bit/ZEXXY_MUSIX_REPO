from clients import db, LOGGER

users_col = db["users"]
chats_col = db["chats"]
settings_col = db["settings"]

START_MEDIA_KEY = "start_media"
GROUP_START_MEDIA_KEY = "group_start_media"
BOT_STATUS_KEY = "bot_status"


async def add_user(user_id: int):
    try:
        await users_col.update_one(
            {"_id": user_id}, {"$set": {"_id": user_id}}, upsert=True
        )
    except Exception as e:
        LOGGER.warning(f"add_user DB error: {e}")


async def add_chat(chat_id: int):
    try:
        await chats_col.update_one(
            {"_id": chat_id}, {"$set": {"_id": chat_id}}, upsert=True
        )
    except Exception as e:
        LOGGER.warning(f"add_chat DB error: {e}")


async def get_all_users():
    try:
        return [doc["_id"] async for doc in users_col.find({})]
    except Exception as e:
        LOGGER.warning(f"get_all_users DB error: {e}")
        return []


async def get_all_chats():
    try:
        return [doc["_id"] async for doc in chats_col.find({})]
    except Exception as e:
        LOGGER.warning(f"get_all_chats DB error: {e}")
        return []


# ---------------------------------------------------------------------------
# /start message ke saath jaane wala media
# — private chat ke liye: owner /addvd /delvd
# — group chat ke liye: owner /addvd2 /delvd2
# ---------------------------------------------------------------------------
async def _set_media(key: str, file_id: str, media_type: str):
    try:
        await settings_col.update_one(
            {"_id": key},
            {"$set": {"file_id": file_id, "media_type": media_type}},
            upsert=True,
        )
    except Exception as e:
        LOGGER.warning(f"set_media DB error ({key}): {e}")


async def _get_media(key: str):
    try:
        doc = await settings_col.find_one({"_id": key})
        if doc:
            return {"file_id": doc["file_id"], "media_type": doc["media_type"]}
        return None
    except Exception as e:
        LOGGER.warning(f"get_media DB error ({key}): {e}")
        return None


async def _delete_media(key: str):
    try:
        await settings_col.delete_one({"_id": key})
    except Exception as e:
        LOGGER.warning(f"delete_media DB error ({key}): {e}")


async def set_start_media(file_id: str, media_type: str):
    await _set_media(START_MEDIA_KEY, file_id, media_type)


async def get_start_media():
    return await _get_media(START_MEDIA_KEY)


async def delete_start_media():
    await _delete_media(START_MEDIA_KEY)


async def set_group_start_media(file_id: str, media_type: str):
    await _set_media(GROUP_START_MEDIA_KEY, file_id, media_type)


async def get_group_start_media():
    return await _get_media(GROUP_START_MEDIA_KEY)


async def delete_group_start_media():
    await _delete_media(GROUP_START_MEDIA_KEY)


# ---------------------------------------------------------------------------
# Bot ka global ON/OFF status (owner: /on /off) — restart ke baad bhi yaad
# rehta hai, kyunki yeh DB mein persist hota hai.
# ---------------------------------------------------------------------------
async def set_bot_status(is_on: bool):
    try:
        await settings_col.update_one(
            {"_id": BOT_STATUS_KEY},
            {"$set": {"is_on": is_on}},
            upsert=True,
        )
    except Exception as e:
        LOGGER.warning(f"set_bot_status DB error: {e}")


async def get_bot_status() -> bool:
    try:
        doc = await settings_col.find_one({"_id": BOT_STATUS_KEY})
        if doc is None:
            return True
        return bool(doc.get("is_on", True))
    except Exception as e:
        LOGGER.warning(f"get_bot_status DB error: {e}")
        return True


# ---------------------------------------------------------------------------
# Per-chat AUTOPLAY setting (Now Playing -> ⚙️ Bot Settings -> Toggle Autoplay)
# ON hone par queue khatam hone ke baad bhi bot khud related agla gaana bajata
# rehta hai — bilkul youtube ke autoplay jaisa.
# ---------------------------------------------------------------------------
AUTOPLAY_KEY = "autoplay"


async def set_autoplay(chat_id: int, value: bool):
    try:
        await settings_col.update_one(
            {"_id": f"{AUTOPLAY_KEY}:{chat_id}"},
            {"$set": {"enabled": bool(value)}},
            upsert=True,
        )
    except Exception as e:
        LOGGER.warning(f"set_autoplay DB error: {e}")


async def get_autoplay(chat_id: int) -> bool:
    try:
        doc = await settings_col.find_one({"_id": f"{AUTOPLAY_KEY}:{chat_id}"})
        if doc is None:
            return False
        return bool(doc.get("enabled", False))
    except Exception as e:
        LOGGER.warning(f"get_autoplay DB error: {e}")
        return False


favourites_col = db["favourites"]

async def set_autoplay_strict(chat_id: int, value: bool):
    await settings_col.update_one(
        {"_id": f"{AUTOPLAY_KEY}:{chat_id}"},
        {"$set": {"enabled": bool(value)}}, upsert=True
    )

async def save_favourite(user_id: int, track: dict):
    item = {"id": str(track["id"])[:120], "title": str(track["title"])[:200]}
    await favourites_col.update_one(
        {"_id": user_id},
        [{"$set": {"tracks": {"$slice": [{"$concatArrays": [
            {"$filter": {"input": {"$ifNull": ["$tracks", []]}, "as": "t",
                         "cond": {"$ne": ["$$t.id", {"$literal": item["id"]}]}}},
            {"$literal": [item]}]}, -100]}}}],
        upsert=True
    )

async def get_favourites(user_id: int):
    doc = await favourites_col.find_one({"_id": user_id})
    return list(reversed(doc.get("tracks", []))) if doc else []

async def clear_favourites(user_id: int):
    await favourites_col.delete_one({"_id": user_id})


async def get_counts():
    return {'users': await users_col.count_documents({}), 'groups': await chats_col.count_documents({})}


import re
from video_library import title_key
video_col = db["video_library"]

async def save_video(entry):
    await video_col.replace_one({"_id": entry["_id"]}, entry, upsert=True)

async def delete_video(key):
    return bool((await video_col.delete_one({"_id": key})).deleted_count)

async def get_video(key):
    return await video_col.find_one({"_id": key})

async def find_videos(query):
    key = title_key(query)
    exact = await get_video(key)
    if exact:
        return [exact]
    return [item async for item in video_col.find({"_id": {"$regex": re.escape(key)}}).sort("_id", 1).limit(8)]

async def set_djmode(chat_id, enabled):
    await settings_col.update_one({"_id": f"djmode:{chat_id}"}, {"$set": {"enabled": bool(enabled)}}, upsert=True)

async def get_djmode(chat_id):
    try:
        doc = await settings_col.find_one({"_id": f"djmode:{chat_id}"})
        return bool(doc and doc.get("enabled"))
    except Exception:
        return True  # Fail closed when settings unavailable.


dj_col = db["authorized_djs"]
async def list_djs(chat_id):
    doc = await dj_col.find_one({"_id": chat_id})
    return (doc or {}).get("users", [])

async def is_authorized_dj(chat_id, user_id):
    return bool(await dj_col.find_one({"_id": chat_id, "users": user_id}, {"_id": 1}))

async def set_authorized_dj(chat_id, user_id, enabled):
    if enabled:
        await dj_col.update_one({"_id": chat_id}, {"$addToSet": {"users": user_id}}, upsert=True)
    else:
        await dj_col.update_one({"_id": chat_id}, {"$pull": {"users": user_id}})
