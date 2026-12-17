"""Playlist commands; existing playback engine and DJ restrictions remain in force."""
import asyncio
import time
from pymongo.errors import DuplicateKeyError, DocumentTooLarge, OperationFailure
from pyrogram import filters
from clients import bot, db as mongo, LOGGER
import play as p
import music_queue as q
import db
import runtime_state as runtime
import playlist_core as pc
from rich_ui import make_button, send_rich
from youtube import search_track, get_stream_url
from assistant_join import ensure_assistant_in_chat

collection = mongo["playlists"]
_creation_slots = asyncio.Semaphore(2)
_last_create = {}
_last_play = {}

def limited(cache, uid, interval):
    now = time.monotonic()
    if now - cache.get(uid, -100) < interval:
        return True
    if len(cache) >= 5000:
        cache.clear()
    cache[uid] = now
    return False

def args(message):
    parts = (message.text or "").split(None, 1)
    return parts[1].strip() if len(parts) == 2 else ""

def playlist_lines(doc):
    return pc.preview_lines(doc)

def buttons(code, in_group):
    rows = []
    if in_group:
        rows.append([make_button("▶ Play playlist", callback="plplay:"+code, style="success")])
    rows.append([make_button("Copy code", copy=code, style="primary")])
    return rows

@bot.on_message(filters.command(["addplaylist", "appendplaylist"]))
async def add_playlist(client, message):
    if not message.from_user:
        return
    uid = message.from_user.id
    raw = args(message)
    append = message.command[0].lower() == "appendplaylist"
    code = None
    try:
        if append:
            parts = raw.split(None, 1)
            if len(parts) != 2 or not pc.valid_code(parts[0]):
                raise ValueError("Use /appendplaylist 123 song one,song two")
            code, raw = parts
        names = pc.parse_names(raw)
        if append:
            existing = await collection.find_one({"_id": f"{uid}:{code}", "owner": uid}, {"_id": 1})
            if not existing:
                return await message.reply_text("Playlist not found in your saved playlists.")
    except ValueError as exc:
        return await message.reply_text(str(exc) + "\nExample: /addplaylist song one,song two,song three")
    except Exception:
        return await message.reply_text("Playlist storage unavailable.")
    if limited(_last_create, uid, 10):
        return await message.reply_text("Please wait a few seconds before creating another playlist.")
    if _creation_slots.locked():
        return await message.reply_text("Playlist creation is busy. Try again shortly.")
    status = await message.reply_text("Searching for playlist tracks…")
    try:
        async with _creation_slots:
            tracks = []
            missing = []
            for index, name in enumerate(names, 1):
                track = await search_track(name)
                if not track:
                    missing.append(name)
                else:
                    tracks.append(track)
                if index % 10 == 0:
                    try:
                        await status.edit_text(f"Searching playlist tracks: {index}/{len(names)}")
                    except Exception:
                        pass
            if missing:
                return await status.edit_text("Playlist not saved. No match for: " + ", ".join(missing)[:500])
            if append:
                if not await pc.append_playlist(collection, uid, code, tracks):
                    return await status.edit_text("Playlist was deleted. No songs added.")
            else:
                code = await pc.save_playlist(collection, uid, tracks, DuplicateKeyError)
            doc = await pc.get_playlist(collection, uid, code)
        if not doc:
            return await status.edit_text("Playlist no longer exists.")
        await status.edit_text("Playlist saved. Code: " + code)
        await send_rich(message, "Ananya Music · PLAYLIST UPDATED" if append else "Ananya Music · PLAYLIST CREATED", playlist_lines(doc), buttons(code, message.chat.type != "private"))
    except ValueError as exc:
        await status.edit_text(str(exc))
    except DocumentTooLarge:
        await status.edit_text("This playlist reached MongoDB's document storage limit. Existing songs are safe; create another playlist.")
    except OperationFailure as exc:
        if exc.code == 10334:
            await status.edit_text("This playlist reached MongoDB's document storage limit. Existing songs are safe; create another playlist.")
        else:
            LOGGER.warning("Playlist database operation failed")
            await status.edit_text("Playlist operation could not be completed. Check /myplaylists before retrying.")
    except Exception:
        LOGGER.warning("Playlist save or reply failed")
        await status.edit_text("Playlist operation could not be completed. Check /myplaylists before retrying.")

@bot.on_message(filters.command("myplaylists"))
async def list_playlists(client, message):
    if not message.from_user:
        return
    try:
        docs = [d async for d in collection.aggregate([
            {"$match":{"owner":message.from_user.id}}, {"$sort":{"_id":1}}, {"$limit":30},
            {"$project":{"code":1,"count":{"$size":"$tracks"},"title":{"$arrayElemAt":["$tracks.title",0]}}}
        ])]
        lines = [f"{d['code']} · {d['count']} tracks · {str(d.get('title') or '')[:80]}" for d in docs]
        await send_rich(message, "YOUR PLAYLISTS", lines + ["Use /playlist CODE or /delplaylist CODE."] if lines else ["No saved playlists. Use /addplaylist song one,song two."])
    except Exception:
        await message.reply_text("Playlist storage unavailable.")

@bot.on_message(filters.command("delplaylist"))
async def delete_playlist(client, message):
    if not message.from_user:
        return
    code = args(message)
    if not pc.valid_code(code):
        return await message.reply_text("Use /delplaylist 123")
    try:
        deleted = await collection.delete_one({"_id": f"{message.from_user.id}:{code}", "owner": message.from_user.id})
        await message.reply_text("Playlist deleted." if deleted.deleted_count else "Playlist not found.")
    except Exception:
        await message.reply_text("Playlist storage unavailable.")

async def play_saved(client, message, user, code):
    if not user or not pc.valid_code(code):
        return await message.reply_text("Use /playlist 123")
    try:
        doc = await pc.get_playlist(collection, user.id, code)
    except Exception:
        return await message.reply_text("Playlist storage unavailable.")
    if not doc:
        return await message.reply_text("Playlist not found in your saved playlists.")
    if message.chat.type == "private":
        return await send_rich(message, "YOUR PLAYLIST", playlist_lines(doc), buttons(code, False))
    if not runtime.assistant_ready:
        return await message.reply_text(p.ASSISTANT_UNAVAILABLE_TEXT)
    cid = message.chat.id
    if await db.get_djmode(cid) and not await p._is_dj(client, cid, user.id):
        return await message.reply_text("DJ mode is active. Only admins and authorized DJs can request tracks.")
    if limited(_last_play, (cid, user.id), 3):
        return await message.reply_text("Please wait a few seconds between requests.")
    if not doc["tracks"]:
        return await message.reply_text("This playlist is empty.")
    if not pc.queue_can_accept(doc["tracks"]):
        return await message.reply_text("Not enough available server RAM for this playlist right now. Clear some queued tracks or try a smaller playlist.")
    tracks = [dict(t, requested_by=user.mention, requested_by_id=user.id, playlist_code=code) for t in doc["tracks"]]
    if not q.is_playing(cid):
        joined, reason = await ensure_assistant_in_chat(cid)
        if not joined:
            return await message.reply_text(p.ASSISTANT_UNAVAILABLE_TEXT if reason == "assistant_unavailable" else p.ASSISTANT_FLOOD_TEXT if reason == "flood_wait" else p.ASSISTANT_NOT_JOINED_TEXT)
        first = tracks.pop(0)
        try:
            first["stream_url"] = await get_stream_url(first["id"])
        except Exception:
            return await message.reply_text("First track unavailable. Playlist remains saved.")
        await p._start_playing(cid, first, message)
        if q.get_now_playing(cid) is not first:
            return  # Existing player already reported failure; no orphan queue.
    for track in tracks:
        q.push(cid, track)
    await send_rich(message, "Ananya Music · PLAYLIST QUEUED",
                    [f"Playlist {code} · {len(doc['tracks'])} tracks", "Songs play in saved order, after any existing queue.",
                     f"Upcoming queue: {len(q.get_queue(cid))}"], [[make_button("Queue", callback="m_queue", style="primary")]])

@bot.on_message(filters.command("playlist"))
@p._serialized
async def play_playlist(client, message):
    await play_saved(client, message, message.from_user, args(message))

@bot.on_callback_query(filters.regex(r"^plplay:[1-9][0-9]{2}$"))
@p._serialized
async def playlist_button(client, cq):
    await cq.answer()
    await play_saved(client, cq.message, cq.from_user, cq.data.split(":", 1)[1])

@bot.on_callback_query(filters.regex("^playlist_menu$"))
async def playlist_menu(client, cq):
    await cq.answer()
    await send_rich(cq.message, "Ananya Music · PLAYLIST STUDIO", [
        "Create: /addplaylist song one,song two,song three",
        "Add more: /appendplaylist 123 song four,song five",
        "No fixed song-count cap; storage and available RAM apply. 100 names per message.",
        "Play: /playlist 123 (in a group with an active voice chat)",
        "Saved lists: /myplaylists", "Delete: /delplaylist 123",
        "Each code is personal. Only catalogue metadata is saved."])
