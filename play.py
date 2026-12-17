import random
import time
import asyncio
import os
import tempfile
import studio_utils as su
import video_library as vl
import commons_video as cv
import dj_policy as policy
from button_theme import inline_button
from rich_ui import send_menu, send_chat_menu, edit_menu
from functools import wraps
from html import escape

from pyrogram import filters, StopPropagation
from pyrogram.enums import ChatMemberStatus
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    InputMediaPhoto,
)
from pytgcalls.types.input_stream import AudioPiped, AudioVideoPiped
from pytgcalls.exceptions import NoActiveGroupCall

import config
import db
import music_queue as q
import progress
import botstate
import runtime_state as runtime
from clients import bot, assistant, call_py, LOGGER, START_TIME
from youtube import search_track, get_stream_url, get_related_track, search_tracks
from helpers import (
    smallcaps_title,
    random_processing_text,
    fancy_italic,
    duration_to_seconds,
    format_uptime,
    expandable_quote,
    strip_quotes,
    smallcaps,
    DIVIDER,
    bullet_lines,
)

from nowplaying import generate_now_playing_card
from assistant_join import ensure_assistant_in_chat

_chat_locks = {}
_active_cards = {}
_video_slots = asyncio.Semaphore(2)
_recent = {}
_request_times = {}
_sleep_tasks = {}
_search_choices = su.ChoiceCache()
_history = {}
_video_choices = su.ChoiceCache()



def _serialized(fn):
    @wraps(fn)
    async def wrapped(client, event):
        chat = getattr(event, "chat", None)
        if chat is None:
            chat = getattr(getattr(event, "message", None), "chat", None)
        chat_id = chat.id if chat else event.chat_id
        async with _chat_locks.setdefault(chat_id, asyncio.Lock()):
            return await fn(client, event)
    return wrapped


def _stream(track):
    if track.get("mode") == "video":
        return AudioVideoPiped(track["stream_url"])
    return AudioPiped(track["stream_url"])


def _queue_text(chat_id):
    current = q.get_now_playing(chat_id)
    items = q.get_queue(chat_id)
    lines = ["<b>Ananya Music · PLAY QUEUE</b>", ""]
    if current:
        lines.append("Now: " + escape(str(current.get("title", ""))[:100]))
    lines.append(f"Upcoming: {len(items)}")
    for i, t in enumerate(items[:15], 1):
        lines.append(f"{i:02d} · " + escape(str(t.get("title", ""))[:85]))
    if len(items) > 15:
        lines.append(f"+ {len(items)-15} more")
    return "\n".join(lines)


OWNER_FILTER = filters.user(config.OWNER_ID) if config.OWNER_ID else filters.create(lambda _, __, ___: False)

ADMIN_STATUSES = (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)

# /addvd chalane ke baad owner ki agli image/video/gif ka wait karte hain (private start message)
_pending_addvd = set()

# /addvd2 chalane ke baad owner ki agli image/video/gif ka wait karte hain (GROUP start message)
_pending_addvd2 = set()

_SEND_MEDIA_MAP_NAME = {"photo": "send_photo", "video": "send_video", "animation": "send_animation"}


# ---------------------------------------------------------------------------
# Peer cache helper — "Peer id invalid" error se bachne ke liye.
# Assistant account jab kisi chat mein direct koi update receive nahi karta
# (sirf VC join karta hai), to pyrogram uska peer/access_hash cache nahi kar
# paata aur baad mein change_stream/leave_group_call fail ho jaata hai.
# Isliye error aane par ek baar dialogs refresh karke retry karte hain.
# ---------------------------------------------------------------------------
async def _refresh_assistant_peers():
    try:
        async for _ in assistant.get_dialogs():
            pass
    except Exception as e:
        LOGGER.warning(f"Peer refresh fail: {e}")


def _is_peer_error(e: Exception) -> bool:
    return isinstance(e, ValueError) and "Peer id invalid" in str(e)


# ---------------------------------------------------------------------------
# Admin / owner check — /skip /pause /resume /stop /reload sirf group admin
# ya bot OWNER_ID ke liye. Normal user sirf /play use kar sakta hai.
# ---------------------------------------------------------------------------
async def _is_group_admin(client, chat_id: int, user_id: int) -> bool:
    if config.OWNER_ID and user_id == config.OWNER_ID:
        return True
    try:
        member = await client.get_chat_member(chat_id, user_id)
        return member.status in ADMIN_STATUSES
    except Exception:
        return False


ADMIN_ONLY_TEXT = f"❌ {smallcaps_title('sirf group admin ya owner hi is command ko use kar sakte hain')}."

NOT_YOUR_REQUEST_TEXT = (
    f"❌ {smallcaps_title('yeh aapka request nahi hai')}!\n"
    f"{smallcaps_title('sirf jisne yeh gaana request kiya hai, ya group ke admin/owner hi ise control kar sakte hain')}."
)


# ---------------------------------------------------------------------------
# Control-permission check — /skip /pause /resume /stop (aur inke inline
# buttons) sirf 3 log use kar sakte hain: jisne current track request kiya
# tha, group admin, ya bot owner. Baaki normal users ko NOT_YOUR_REQUEST_TEXT
# dikhaya jaata hai.
# ---------------------------------------------------------------------------
async def _is_dj(client, chat_id, user_id):
    if not user_id:
        return False
    if await _is_group_admin(client, chat_id, user_id):
        return True
    try:
        if not await db.is_authorized_dj(chat_id, user_id):
            return False
        member = await client.get_chat_member(chat_id, user_id)
        return member.status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except Exception:
        return False

async def _can_control(client, chat_id: int, user_id: int) -> bool:
    if not user_id:
        return False
    privileged = await _is_dj(client, chat_id, user_id)
    track = q.get_now_playing(chat_id)
    return policy.may_control(privileged, await db.get_djmode(chat_id), user_id, track)



ASSISTANT_NOT_JOINED_TEXT = (
    f"❌ **{smallcaps_title('mera assistant account is group mein nahi hai')}!**\n\n"
    f"{smallcaps_title('music bajane ke liye assistant account ka group mein hona zaroori hai')}.\n"
    f"👉 @{config.ASSISTANT_USERNAME} {smallcaps_title('ko group mein add karo, ya isse group join karwao')}.\n\n"
    f"{smallcaps_title('phir dobara')} `/play` {smallcaps_title('karo')}."
)

ASSISTANT_UNAVAILABLE_TEXT = "Playback engine unavailable. Owner: check /status and replace an invalid assistant session in Railway Variables."

ASSISTANT_FLOOD_TEXT = (
    f"⏳ {smallcaps_title('telegram ne thodi der ke liye rate-limit laga diya hai, thodi der baad dobara try karo')}."
)


# ---------------------------------------------------------------------------
# Owner: /on /off — pura bot chalu/band karne ke liye global switch.
# OFF hone par bot kisi bhi message/button ka jawab nahi deta, sirf /on /off
# chalte rehte hain. DB mein persist hota hai, isliye restart ke baad bhi
# wahi status yaad rehta hai.
# ---------------------------------------------------------------------------
@bot.on_message(filters.command("on") & OWNER_FILTER)
async def on_command(client, message: Message):
    botstate.set_enabled(True)
    await db.set_bot_status(True)
    await message.reply_text(f"✅ {smallcaps_title('bot on kar diya gaya hai')}.")


@bot.on_message(filters.command("off") & OWNER_FILTER)
async def off_command(client, message: Message):
    botstate.set_enabled(False)
    await db.set_bot_status(False)
    await message.reply_text(
        f"🔴 {smallcaps_title('bot off kar diya gaya hai')}.\n"
        f"{smallcaps_title('ab sirf')} `/on` {smallcaps_title('kaam karega')}."
    )


def _off_blocker(_, __, message: Message) -> bool:
    if botstate.is_enabled():
        return False
    text = message.text or message.caption or ""
    # /on aur /off hamesha chalne chahiye, chahe bot OFF hi ho
    command = text.split(None, 1)[0].split("@", 1)[0].lower() if text else ""
    return command not in ("/on", "/off", "/status", "/ping")


def _off_blocker_cb(_, __, cq: CallbackQuery) -> bool:
    return not botstate.is_enabled() and not (cq.data and cq.data.startswith("sysmon_") and _monitor_is_owner(cq))


# group=-1 -> yeh handler sabse pehle chalta hai; OFF hone par isse aage kisi
# aur handler tak message/callback pahunchta hi nahi (StopPropagation).
@bot.on_message(filters.create(_off_blocker), group=-1)
async def _blocked_while_off(client, message: Message):
    raise StopPropagation


@bot.on_callback_query(filters.create(_off_blocker_cb), group=-1)
async def _blocked_cb_while_off(client, cq: CallbackQuery):
    await cq.answer(smallcaps_title("bot abhi off hai"), show_alert=True)
    raise StopPropagation


def _btn(text: str, *, style: str = None, **kwargs) -> InlineKeyboardButton:
    return inline_button(text, style=style, **kwargs)


def _controls_keyboard():
    return InlineKeyboardMarkup([
        [_btn("▶ Resume", callback_data="m_resume", style="success"),
         _btn("Ⅱ Pause", callback_data="m_pause", style="primary"),
         _btn("⏭ Skip", callback_data="m_skip", style="primary")],
        [_btn("↻ Replay", callback_data="m_replay"),
         _btn("☷ Queue", callback_data="m_queue"),
         _btn("⇄ Shuffle", callback_data="m_shuffle")],
        [_btn("♡ Save", callback_data="m_save", style="success"), _btn("⟳ Loop", callback_data="m_loop")],
        [_btn("■ Stop", callback_data="m_stop", style="danger"),
         _btn("× Close", callback_data="m_close", style="danger")]
    ])


def _start_keyboard(bot_username: str, owner_monitor: bool = False):
    return InlineKeyboardMarkup(
        [
            [
                _btn(
                    f"➕ {smallcaps_title('add me to your group')}",
                    url=f"https://t.me/{bot_username}?startgroup=true",
                    style="success",
                )
            ],
            [
                _btn(f"👑 {smallcaps_title('owner')}", url=config.OWNER_URL, style="primary"),
                _btn(f"🛠 {smallcaps_title('support')}", url=config.SUPPORT_URL, style="primary"),
            ],
            [
                _btn(f"📢 {smallcaps_title('channel')}", url=config.CHANNEL_URL, style="primary"),
                _btn(f"❓ {smallcaps_title('help')}", callback_data="help_menu", style="primary"),
            ],
            [_btn("🎵 Playlist Studio", callback_data="playlist_menu", style="success")],
            *([[_btn("📊 Live System", callback_data="sysmon_start", style="primary")]] if owner_monitor else []),
        ]
    )


def _help_keyboard():
    return InlineKeyboardMarkup(
        [[_btn(f"🔙 {smallcaps_title('back')}", callback_data="back_to_start", style="primary")]]
    )


async def _safe_quote_send(action, text: str):
    """
    Message bhejta/edit karta hai expandable quote ke saath. Agar tumhari
    pyrogram/kurigram build `<blockquote expandable>` support na kare, to bina
    kisi crash ke wahi message plain (bina quote) chala jaata hai — text style
    bilkul same rehta hai.
    """
    try:
        return await action(text)
    except Exception as e:
        LOGGER.warning(f"Quote send fail, plain fallback: {e}")
        return await action(strip_quotes(text))


async def _send_welcome(chat_id: int, text: str, reply_markup, media: dict = None):
    """Diye gaye media (photo/video/gif) ke saath ya sirf text ke saath welcome bhejta hai."""
    if media:
        send_func = getattr(bot, _SEND_MEDIA_MAP_NAME.get(media["media_type"], "send_photo"))
        try:
            return await _safe_quote_send(
                lambda t: send_func(chat_id, media["file_id"], caption=t, reply_markup=reply_markup),
                text,
            )
        except Exception as e:
            LOGGER.warning(f"Start media send fail, text fallback: {e}")
    return await send_chat_menu(chat_id, text, reply_markup)


async def _edit_body(cq_message, text: str, reply_markup):
    """Callback pe message edit karta hai — chahe woh media caption ho ya plain text."""
    if cq_message.photo or cq_message.video or cq_message.animation:
        await _safe_quote_send(lambda t: cq_message.edit_caption(t, reply_markup=reply_markup), text)
    else:
        await edit_menu(cq_message, text, reply_markup)



HELP_TEXT = (
    "<b>Ananya Music · COMMANDS</b>\n\n"
    "/vplay name — registered or public-domain music video (admin)\n"
    "/vsearch name — search both sources\n"
    "/vsearch name — search video library\n"
    "/vplay — reply to a video (admin; 20 MB)\n"
    "/history · /djmode on/off (admin)\n"
    "/playforce name · /vplayforce name (admin/DJ as applicable)\n"
    "/auth (reply) · /unauth (reply) · /authlist · /playmode\n"
    "/activevc · /activev (owner DM) · /player\n"
    "Owner DM: /addvideo name · /delvideo name\n"
    "/addplaylist song one,song two — create a personal playlist\n"
    "/playlist 123 — play saved playlist in a group\n"
    "/appendplaylist 123 song one,song two — add more songs, no fixed song-count cap\n"
    "/myplaylists · /delplaylist 123\n"
    "/queue — upcoming songs\n"
    "/shuffle — shuffle queue\n"
    "/remove 2 — remove second queued track\n"
    "/nowplaying — current track\n"
    "/help — show commands · /status · /ping (owner DM)\n"
    "/search name — interactive song choices\n"
    "/playnext name — priority request (admin)\n"
    "/playfile — reply to audio (admin)\n"
    "/settings · /stats (owner) · /replay\n"
    "/loop · /autoplay on/off · /move 3 1 · /clearqueue\n"
    "/sleep 30 · /sleep off · /favourites (private)\n\n"
    "🦋 **ᴀᴠᴀɪʟᴀʙʟᴇ ᴄᴏᴍᴍᴀɴᴅs**\n\n"
    "`/play <song>` — gaana bajao ya queue mein daalo\n"
    "`/skip` — agla gaana _(admin only)_\n"
    "`/pause` — pause karo _(admin only)_\n"
    "`/resume` — resume karo _(admin only)_\n"
    "`/stop` — band karo _(admin only)_\n"
    "`/reload` — bot ko refresh karo _(admin only)_\n"
    "`/id` — apni/group ki ID dekho"
)


def _welcome_text(user_name: str, user_id: int, bot_name: str, bot_username: str) -> str:
    return (
        "<b>Ananya Music / NEXT GEN</b>\n"
        "━━━━━━━━━━━━━━━━\n\n"
        f"Welcome, {escape(str(user_name))}.\n"
        "Your group. Your music.\n\n"
        "♫  Audio streaming · /play\n"
        "▣  Video streaming · /vplay\n"
        "☷  Queue studio · /queue\n"
        "↻  Playback controls · /help\n\n"
        "Add the bot to your group to get started."
    )


def _group_start_text(bot_name: str) -> str:
    return (
        "<b>Ananya Music · GROUP STUDIO</b>\n"
        "━━━━━━━━━━━━━━━━\n"
        "/play song name — audio\n"
        "/vplay — reply to an authorized video (admin)\n"
        "/queue · /shuffle · /remove · /nowplaying\n"
        "/loop · /autoplay · /search · /sleep\n"
        "/pause · /resume · /skip · /stop"
    )


# ---------------------------------------------------------------------------
# /start
# ---------------------------------------------------------------------------
@bot.on_message(filters.command("help"))
async def help_command(client, message):
    await send_menu(message, HELP_TEXT, _help_keyboard())


@bot.on_message(filters.command("start"))
async def start_cmd(client, message: Message):
    await db.add_user(message.from_user.id)
    me = await bot.get_me()

    if message.chat.type != "private":
        # Group mein /start — alag message, alag media (/addvd2 se set), live uptime
        await db.add_chat(message.chat.id)
        media = await db.get_group_start_media()
        await _send_welcome(
            message.chat.id,
            _group_start_text(me.first_name),
            _start_keyboard(me.username),
            media,
        )
    else:
        # Private /start — purana welcome message, purana media (/addvd se set)
        media = await db.get_start_media()
        await _send_welcome(
            message.chat.id,
            _welcome_text(message.from_user.first_name, message.from_user.id, me.first_name, me.username),
            _start_keyboard(me.username, owner_monitor=_monitor_is_owner(message)),
            media,
        )

    # Owner ko batao ki kisne bot use kiya (private chat mein)
    if message.chat.type == "private" and config.OWNER_ID and message.from_user.id != config.OWNER_ID:
        try:
            await bot.send_message(
                config.OWNER_ID,
                f"👤 Bot use kiya:\n"
                f"Name: {message.from_user.first_name}\n"
                f"Username: @{message.from_user.username}\n"
                f"ID: `{message.from_user.id}`",
            )
        except Exception as e:
            LOGGER.warning(f"Owner notify fail: {e}")


@bot.on_callback_query(filters.regex("^help_menu$"))
async def help_menu_cb(client, cq: CallbackQuery):
    await cq.answer()
    await _edit_body(cq.message, HELP_TEXT, _help_keyboard())


@bot.on_callback_query(filters.regex("^back_to_start$"))
async def back_to_start_cb(client, cq: CallbackQuery):
    await cq.answer()
    me = await bot.get_me()
    if cq.message.chat.type != "private":
        text = _group_start_text(me.first_name)
    else:
        text = _welcome_text(cq.from_user.first_name, cq.from_user.id, me.first_name, me.username)
    await _edit_body(cq.message, text, _start_keyboard(me.username, owner_monitor=_monitor_is_owner(cq)))


# ---------------------------------------------------------------------------
# Bot ko group mein add kiya jaana
# ---------------------------------------------------------------------------
@bot.on_message(filters.new_chat_members)
async def added_to_group(client, message: Message):
    me = await bot.get_me()
    if not any(u.id == me.id for u in message.new_chat_members):
        return

    await db.add_chat(message.chat.id)
    adder = message.from_user.first_name if message.from_user else "there"

    await message.reply_text(
        f"🎉 ʜᴇʏ **{adder}**!\n\n"
        f"ᴛʜᴀɴᴋ ʏᴏᴜ ғᴏʀ ᴀᴅᴅɪɴɢ **[Ananya Music](https://t.me/{me.username})** ɪɴ {message.chat.title}.\n\n"
        f"🎶 **Ananya Music** ɪs ɴᴏᴡ ʀᴇᴀᴅʏ ᴛᴏ sᴛʀᴇᴀᴍ ᴍᴜsɪᴄ, ᴍᴀɴᴀɢᴇ ᴄʜᴀᴛs ᴀɴᴅ ᴅᴇʟɪᴠᴇʀ ᴛʜᴇ ʙᴇsᴛ ᴇxᴘᴇʀɪᴇɴᴄᴇ.",
        reply_markup=_start_keyboard(me.username),
        disable_web_page_preview=True,
    )


# ---------------------------------------------------------------------------
# /play — sabke liye khula hai
# ---------------------------------------------------------------------------
@bot.on_message(filters.command(["play", "playnext", "playforce"]) & filters.group)
@_serialized
async def play_command(client, message: Message):
    if not runtime.assistant_ready:
        return await message.reply_text(ASSISTANT_UNAVAILABLE_TEXT)
    if not message.from_user:
        return await message.reply_text("Use your personal account to request music.")
    key = (message.chat.id, message.from_user.id)
    now = time.monotonic()
    if now - _request_times.get(key, -100) < 3:
        return await message.reply_text("Please wait a few seconds between requests.")
    if len(_request_times) > 5000:
        _request_times.clear()
    _request_times[key] = now
    if len(message.command) < 2:
        return await message.reply_text(
            f"❌ {smallcaps_title('gaane ka naam bhi likho')}!\nExample: `/play Aaj Ki Raat`"
        )

    cmd = message.command[0].lower()
    priority = cmd == "playnext"
    force = cmd == "playforce"
    if (priority or force) and not await _is_dj(client, message.chat.id, message.from_user.id):
        return await message.reply_text(ADMIN_ONLY_TEXT)
    if await db.get_djmode(message.chat.id) and not await _is_dj(client, message.chat.id, message.from_user.id):
        return await message.reply_text("DJ mode is active. Only admins and authorized DJs can request tracks.")
    query = message.text.split(None, 1)[1][:160]
    await _request_catalogue(message, query=query, priority=priority, force=force)


async def _request_catalogue(message, query=None, selected=None, priority=False, requester_user=None, force=False):
    user = requester_user or message.from_user
    if not runtime.assistant_ready:
        return await message.reply_text(ASSISTANT_UNAVAILABLE_TEXT)
    if not user:
        return
    chat_id = message.chat.id
    if (force or priority or await db.get_djmode(chat_id)) and not await _is_dj(bot, chat_id, user.id):
        return await message.reply_text("DJ mode is active. Only admins and authorized DJs can request tracks.")
    if not force and q.is_playing(chat_id) and len(q.get_queue(chat_id)) >= 30:
        return await message.reply_text("Queue is full (30 tracks).")
    requester = user.mention
    requester_id = user.id

    # Pehle confirm karo ki assistant account is group mein hai — nahi hai to
    # VC join hi nahi ho paayega. Khud join karwane ki koshish yahin hoti hai.
    joined, reason = await ensure_assistant_in_chat(chat_id)
    if not joined:
        if reason == "assistant_unavailable":
            return await message.reply_text(ASSISTANT_UNAVAILABLE_TEXT)
        if reason == "flood_wait":
            return await message.reply_text(ASSISTANT_FLOOD_TEXT)
        return await message.reply_text(ASSISTANT_NOT_JOINED_TEXT)

    status = await message.reply_text(random_processing_text())

    track = dict(selected) if selected else await search_track(query)
    if not track:
        return await status.edit_text(f"❌ {smallcaps_title('kuch nahi mila, doosra naam try karo')}.")

    # Naya API gaana download karke deta hai — thoda time lagta hai, isliye
    # yahan tab tak wait hota hai jab tak gaana ready na ho (max 3 minute).
    try:
        await status.edit_text(f"⏳ {smallcaps_title('gaana download ho raha hai, thoda ruko')}...")
    except Exception:
        pass

    try:
        stream_url = await get_stream_url(track["id"])
    except Exception as e:
        LOGGER.error(f"Stream URL error: {e}")
        return await status.edit_text(
            f"❌ {smallcaps_title('download error')} — "
            f"{smallcaps_title('gaana load nahi ho paya, thodi der baad try karo ya koi aur gaana bhejo')}."
        )


    track["stream_url"] = stream_url
    track["requested_by"] = requester
    track["requested_by_id"] = requester_id

    # Force replaces only the current track, never the rest of the queue.
    if q.is_playing(chat_id) and not force:
        if len(q.get_queue(chat_id)) >= 30:
            return await status.edit_text("Queue is full (30 tracks).")
        position = q.push(chat_id, track, priority=priority)
        await status.delete()
        await message.reply_text(
            f"🎵 {smallcaps_title('added to queue at')} #{position}\n"
            f"📝 {smallcaps_title('title')} : {track['title']}\n"
            f"🕐 {smallcaps_title('duration')} : {track['duration']} ᴍɪɴᴜᴛᴇs\n"
            f"👤 {smallcaps_title('requested')} : {requester}"
        )
        return

    await status.delete()
    await _start_playing(chat_id, track, message)


async def _start_playing(chat_id: int, track: dict, message: Message):
    """VC join/change karke track play karta hai aur Now Playing card bhejta hai."""
    try:
        try:
            if q.is_playing(chat_id):
                await call_py.change_stream(chat_id, _stream(track))
            else:
                await call_py.join_group_call(chat_id, _stream(track))
        except NoActiveGroupCall:
            return await message.reply_text(
                f"❌ **{smallcaps_title('voice chat active nahi hai')}!**\n\n"
                f"{smallcaps_title('pehle group mein voice chat start karo')}:\n"
                "Group Settings → Voice Chat → Start Voice Chat\n\n"
                f"{smallcaps_title('phir')} `/play` {smallcaps_title('dobara bhejo')}."
            )
        except Exception as e:
            if _is_peer_error(e):
                await _refresh_assistant_peers()
            try:
                if q.is_playing(chat_id):
                    raise e
                await call_py.change_stream(chat_id, _stream(track))
            except Exception as e2:
                LOGGER.error(f"Play error: {e2}")
                return await message.reply_text(
                    f"❌ **{smallcaps_title('play nahi ho paya')}**\n\n"
                    f"{smallcaps_title('voice chat active hai ya nahi ek baar check kar lo, phir dobara try karo')}."
                )

        q.set_now_playing(chat_id, track)
        await _send_now_playing(chat_id, track, message)

    except Exception as e:
        LOGGER.error(f"_start_playing fatal error: {e}")
        await message.reply_text(f"❌ {smallcaps_title('kuch gadbad ho gayi, dobara try karo')}.")


def _now_playing_caption(track: dict) -> str:
    mode = "VIDEO" if track.get("mode") == "video" else "AUDIO"
    title = escape(str(track.get("title") or "Unknown")[:180])
    artist = escape(str(track.get("channel") or "Local media")[:160])
    duration = escape(str(track.get("duration") or "Live"))
    return (
        f"<b>Ananya Music · {mode}</b>\n"
        f"<b>{title}</b>\n"
        f"{artist}\n\n"
        f"Duration · {duration}\n"
        + (f'<a href="{escape(track["source_page"], quote=True)}">Source &amp; license</a>\n' if track.get("source_page") else "")
        + "━━━━━━━━━━━━━━━━"
    )


async def _send_now_playing(chat_id: int, track: dict, message: Message = None, edit_message: Message = None):
    """
    Now Playing card bhejta hai. Agar `edit_message` diya gaya hai (jaise skip
    button se), to naya message bhejne/purana delete karne ke bajaye wahi
    message in-place update ho jaata hai — isse card kabhi "gayab" nahi hota,
    bas apne aap refresh ho jaata hai.
    """
    if su.is_catalogue(track):
        recent = _recent.setdefault(chat_id, [])
        recent.append(track["id"])
        del recent[:-20]
        if len(_recent) > 1000:
            _recent.pop(next(iter(_recent)), None)
    history = _history.setdefault(chat_id, [])
    item = (str(track.get("id")), str(track.get("title") or "Untitled")[:100], track.get("mode") == "video")
    if not history or history[-1] != item:
        history.append(item)
        del history[:-15]
    if len(_history) > 500:
        _history.pop(next(iter(_history)), None)
    caption = _now_playing_caption(track)
    card = await generate_now_playing_card(track.get("thumbnail"), track["title"], track["duration"])
    markup = _controls_keyboard()
    media = card or track.get("thumbnail")

    sent = None

    if edit_message is not None:
        try:
            if media:
                sent = await edit_message.edit_media(InputMediaPhoto(media, caption=caption), reply_markup=markup)
            else:
                sent = await edit_message.edit_text(caption, reply_markup=markup, disable_web_page_preview=True)
        except Exception as e:
            LOGGER.warning(f"Now playing in-place edit fail, naya message bhej rahe hain: {e}")

    if sent is None:
        try:
            if media:
                sent = await _safe_quote_send(
                    lambda t: bot.send_photo(chat_id, media, caption=t, reply_markup=markup), caption
                )
            elif message is not None:
                sent = await _safe_quote_send(
                    lambda t: message.reply_text(t, reply_markup=markup, disable_web_page_preview=True), caption
                )
            else:
                sent = await _safe_quote_send(
                    lambda t: bot.send_message(chat_id, t, reply_markup=markup, disable_web_page_preview=True),
                    caption,
                )
        except Exception as e:
            LOGGER.warning(f"Now playing card send fail: {e}")
            plain = strip_quotes(caption)
            if message is not None:
                sent = await message.reply_text(plain, reply_markup=markup, disable_web_page_preview=True)
            else:
                sent = await bot.send_message(chat_id, plain, reply_markup=markup, disable_web_page_preview=True)


    # 🎚️ Live progress bar shuru — gaana ke saath 00:00 se duration tak khud
    # aage badhta rahega, jaise screenshot mein dikha tha.
    if sent is not None:
        _active_cards[chat_id] = sent.id
        total_sec = duration_to_seconds(track.get("duration"))
        progress.start(chat_id, track["id"])
        progress.start_updater(
            chat_id, sent,
            lambda: _now_playing_caption(track),
            _controls_keyboard,
            track["id"], total_sec,
        )

    return sent


# ---------------------------------------------------------------------------
# Stream khatam hone par queue se agla gaana
# ---------------------------------------------------------------------------
@call_py.on_stream_end()
@_serialized
async def on_stream_end(client, update):
    chat_id = update.chat_id
    current = q.get_now_playing(chat_id)
    if not current:
        return
    if current.get("mode") == "video" and "audio" in type(update).__name__.lower():
        return
    if q.is_looping(chat_id):
        try:
            if su.is_catalogue(current):
                current["stream_url"] = await get_stream_url(current["id"])
            await call_py.change_stream(chat_id, _stream(current))
            q.set_state(chat_id, "playing")
            await _send_now_playing(chat_id, current)
            return
        except Exception:
            q.toggle_loop(chat_id)
            LOGGER.warning("Repeat failed")
    next_track = q.pop_next(chat_id)
    if not next_track and su.is_catalogue(current) and botstate.is_enabled() and await db.get_autoplay(chat_id):
        try:
            recent = _recent.get(chat_id, [])
            next_track = await get_related_track(current.get("channel") or current["title"], current["id"], recent)
            if next_track:
                next_track["stream_url"] = await get_stream_url(next_track["id"])
                next_track["requested_by"] = "Auto DJ"
        except Exception:
            next_track = None
            LOGGER.warning("Autoplay unavailable")

    if not next_track:
        q.set_now_playing(chat_id, None)
        progress.clear(chat_id)
        try:
            await call_py.leave_group_call(chat_id)
        except Exception as e:
            LOGGER.warning(f"Auto leave fail: {e}")
        return


    try:
        if su.is_catalogue(next_track):
            next_track["stream_url"] = await get_stream_url(next_track["id"])
        try:
            await call_py.change_stream(chat_id, _stream(next_track))
        except Exception as e:
            if _is_peer_error(e):
                await _refresh_assistant_peers()
            await call_py.join_group_call(chat_id, _stream(next_track))

        q.set_now_playing(chat_id, next_track)
        await _send_now_playing(chat_id, next_track)
    except Exception as e:
        LOGGER.error(f"Auto-play next error: {e}")
        q.dispose(next_track)
        q.clear(chat_id)
        progress.clear(chat_id)
        try:
            await call_py.leave_group_call(chat_id)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# /skip /pause /resume /stop — sirf group admin/owner
# ---------------------------------------------------------------------------
@bot.on_message(filters.command("skip") & filters.group)
@_serialized
async def skip_command(client, message: Message):
    if not message.from_user or not await _can_control(client, message.chat.id, message.from_user.id):
        return await message.reply_text(NOT_YOUR_REQUEST_TEXT)

    chat_id = message.chat.id
    next_track = q.pop_next(chat_id)
    if not next_track:
        q.set_now_playing(chat_id, None)
        progress.clear(chat_id)
        try:
            await call_py.leave_group_call(chat_id)
        except Exception:
            pass
        return await message.reply_text(f"⏭ {smallcaps_title('queue khaali hai, vc se nikal gaya')}.")

    try:
        if su.is_catalogue(next_track):
            next_track["stream_url"] = await get_stream_url(next_track["id"])
    except Exception:
        q.dispose(next_track)
        return await message.reply_text("Next track unavailable. Try /skip again.")
    try:
        await call_py.change_stream(chat_id, _stream(next_track))
    except Exception as e:
        if _is_peer_error(e):
            await _refresh_assistant_peers()
        try:
            await call_py.join_group_call(chat_id, _stream(next_track))
        except Exception as e2:
            q.dispose(next_track)
            LOGGER.error(f"Skip error: {e2}")
            return await message.reply_text(f"❌ {smallcaps_title('skip nahi ho paya, dobara try karo')}.")

    q.set_now_playing(chat_id, next_track)
    await _send_now_playing(chat_id, next_track, message)


@bot.on_message(filters.command("pause") & filters.group)
@_serialized
async def pause_command(client, message: Message):
    if not message.from_user or not await _can_control(client, message.chat.id, message.from_user.id):
        return await message.reply_text(NOT_YOUR_REQUEST_TEXT)
    try:
        await call_py.pause_stream(message.chat.id)
        q.set_state(message.chat.id, "paused")
        progress.pause(message.chat.id)
        await message.reply_text(f"⏸ {smallcaps_title('paused')}.")
    except Exception as e:
        await message.reply_text(f"❌ {e}")


@bot.on_message(filters.command("resume") & filters.group)
@_serialized
async def resume_command(client, message: Message):
    if not message.from_user or not await _can_control(client, message.chat.id, message.from_user.id):
        return await message.reply_text(NOT_YOUR_REQUEST_TEXT)
    try:
        await call_py.resume_stream(message.chat.id)
        q.set_state(message.chat.id, "playing")
        progress.resume(message.chat.id)
        await message.reply_text(f"▶️ {smallcaps_title('resumed')}.")
    except Exception as e:
        await message.reply_text(f"❌ {e}")


@bot.on_message(filters.command(["stop", "end"]) & filters.group)
@_serialized
async def stop_command(client, message: Message):
    if not message.from_user or not await _can_control(client, message.chat.id, message.from_user.id):
        return await message.reply_text(NOT_YOUR_REQUEST_TEXT)
    try:
        await call_py.leave_group_call(message.chat.id)
    except Exception:
        pass
    q.clear(message.chat.id)
    progress.clear(message.chat.id)
    await message.reply_text(f"⏹️ {smallcaps_title('voice chat band kar diya')}.")


# ---------------------------------------------------------------------------
# /reload — sirf group admin/owner. Check karta hai bot khud admin hai ya nahi.
# ---------------------------------------------------------------------------
@bot.on_message(filters.command("reload") & filters.group)
async def reload_command(client, message: Message):
    if not await _is_group_admin(client, message.chat.id, message.from_user.id):
        return await message.reply_text(ADMIN_ONLY_TEXT)

    me = await bot.get_me()
    try:
        bot_member = await client.get_chat_member(message.chat.id, me.id)
        is_bot_admin = bot_member.status in ADMIN_STATUSES
    except Exception as e:
        LOGGER.warning(f"Reload admin-check fail: {e}")
        is_bot_admin = False

    if is_bot_admin:
        await message.reply_text(f"✅ {smallcaps_title('reloaded successfully')}.")
    else:
        await message.reply_text(
            f"❌ {smallcaps_title('mujhe pehle group admin banao, phir')} `/reload` {smallcaps_title('karo')}."
        )


# ---------------------------------------------------------------------------
# Inline buttons (Now Playing card ke neeche)
# ---------------------------------------------------------------------------

@bot.on_callback_query(filters.regex("^m_"))
@_serialized
async def controls_callback(client, cq: CallbackQuery):
    chat_id = cq.message.chat.id
    action = cq.data

    # Skip/pause/resume/stop buttons — commands jaisa hi permission check:
    # sirf jisne current track request kiya tha, ya group admin/owner.
    if action not in ("m_queue", "m_close", "m_save") and not await _can_control(client, chat_id, cq.from_user.id):
        return await cq.answer(NOT_YOUR_REQUEST_TEXT, show_alert=True)
    if _active_cards.get(chat_id) != cq.message.id and action not in ("m_close", "m_queue"):
        return await cq.answer("This player is no longer active.", show_alert=True)


    try:
        if action == "m_save":
            track = q.get_now_playing(chat_id)
            if not track or not su.is_catalogue(track):
                return await cq.answer("Only audio catalogue tracks can be saved.", show_alert=True)
            await db.save_favourite(cq.from_user.id, track)
            await cq.answer("Saved. Open /favourites in private chat.", show_alert=True)
        elif action == "m_loop":
            enabled = q.toggle_loop(chat_id)
            await cq.answer("Repeat one: " + ("ON" if enabled else "OFF"))
        elif action == "m_queue":
            await cq.answer()
            await cq.message.reply_text(_queue_text(chat_id))
        elif action == "m_shuffle":
            random.shuffle(q.get_queue(chat_id))
            await cq.answer("Queue shuffled")
        elif action == "m_resume":
            await call_py.resume_stream(chat_id)
            q.set_state(chat_id, "playing")
            progress.resume(chat_id)
            await cq.answer("▶️ Resumed")

        elif action == "m_pause":
            await call_py.pause_stream(chat_id)
            q.set_state(chat_id, "paused")
            progress.pause(chat_id)
            await cq.answer("⏸ Paused")

        elif action == "m_replay":
            track = q.get_now_playing(chat_id)
            if track:
                if su.is_catalogue(track):
                    track["stream_url"] = await get_stream_url(track["id"])
                await call_py.change_stream(chat_id, _stream(track))
                q.set_state(chat_id, "playing")
                progress.replay(chat_id)
                await cq.answer("🔁 Replaying")
            else:
                await cq.answer(smallcaps_title("kuch bhi nahi baj raha"), show_alert=True)

        elif action == "m_skip":
            await cq.answer("⏭ Skipping")
            next_track = q.pop_next(chat_id)
            if not next_track:
                q.set_now_playing(chat_id, None)
                progress.clear(chat_id)
                await call_py.leave_group_call(chat_id)
                try:
                    await cq.message.edit_reply_markup(None)
                except Exception:
                    pass
                await cq.message.reply_text(f"⏭ {smallcaps_title('queue khaali hai, vc se nikal gaya')}.")
            else:
                if su.is_catalogue(next_track):
                    next_track["stream_url"] = await get_stream_url(next_track["id"])
                await call_py.change_stream(chat_id, _stream(next_track))
                q.set_now_playing(chat_id, next_track)
                # Naya message bhejne ke bajaye wahi card in-place update ho jaata hai
                # (_send_now_playing khud naye track ka progress bar shuru kar deta hai)
                await _send_now_playing(chat_id, next_track, edit_message=cq.message)

        elif action == "m_stop":
            await call_py.leave_group_call(chat_id)
            q.clear(chat_id)
            progress.clear(chat_id)
            await cq.answer("⏹ Stopped")
            try:
                await cq.message.edit_reply_markup(None)
            except Exception:
                pass
            await cq.message.reply_text(f"⏹️ {smallcaps_title('voice chat band kar diya')}.")

        elif action == "m_close":

            if _active_cards.get(chat_id) == cq.message.id:
                if not await _can_control(client, chat_id, cq.from_user.id):
                    return await cq.answer(NOT_YOUR_REQUEST_TEXT, show_alert=True)
                progress.cancel_task(chat_id)
                _active_cards.pop(chat_id, None)
            await cq.answer()
            await cq.message.delete()

    except Exception as e:
        if action == "m_skip" and "next_track" in locals() and next_track is not q.get_now_playing(chat_id):
            q.dispose(next_track)
        LOGGER.warning(f"Callback error ({action}): {e}")
        await cq.answer(f"❌ {e}", show_alert=True)


# ---------------------------------------------------------------------------
# Owner: /addvd /delvd — /start message ke saath jaane wala image/video/gif
# ---------------------------------------------------------------------------
@bot.on_message(filters.command("addvd") & OWNER_FILTER)
async def addvd_command(client, message: Message):
    _pending_addvd.add(message.from_user.id)
    await message.reply_text(
        f"🖼 {smallcaps_title('ab ek image, video ya gif bhejo — wahi ab se PRIVATE start message ke saath sabko jayega')}."
    )


@bot.on_message(filters.command("delvd") & OWNER_FILTER)
async def delvd_command(client, message: Message):
    await db.delete_start_media()
    _pending_addvd.discard(message.from_user.id)
    await message.reply_text(f"🗑 {smallcaps_title('private start message media hata diya gaya')}.")


@bot.on_message(filters.command("addvd2") & OWNER_FILTER)
async def addvd2_command(client, message: Message):
    _pending_addvd2.add(message.from_user.id)
    await message.reply_text(
        f"🖼 {smallcaps_title('ab ek image, video ya gif bhejo — wahi ab se GROUP start message ke saath sabko jayega')}."
    )


@bot.on_message(filters.command("delvd2") & OWNER_FILTER)
async def delvd2_command(client, message: Message):
    await db.delete_group_start_media()
    _pending_addvd2.discard(message.from_user.id)
    await message.reply_text(f"🗑 {smallcaps_title('group start message media hata diya gaya')}.")


@bot.on_message(
    (filters.photo | filters.video | filters.animation)
    & OWNER_FILTER
    & filters.create(
        lambda _, __, m: bool(m.from_user)
        and (m.from_user.id in _pending_addvd or m.from_user.id in _pending_addvd2)
    )
)
async def addvd_receive(client, message: Message):
    is_group_variant = message.from_user.id in _pending_addvd2
    _pending_addvd.discard(message.from_user.id)
    _pending_addvd2.discard(message.from_user.id)

    if message.photo:
        file_id, media_type = message.photo.file_id, "photo"
    elif message.video:
        file_id, media_type = message.video.file_id, "video"
    elif message.animation:
        file_id, media_type = message.animation.file_id, "animation"
    else:
        return

    if is_group_variant:
        await db.set_group_start_media(file_id, media_type)
        await message.reply_text(f"✅ {smallcaps_title('group start message media set ho gaya')}.")
    else:
        await db.set_start_media(file_id, media_type)
        await message.reply_text(f"✅ {smallcaps_title('private start message media set ho gaya')}.")


# ---------------------------------------------------------------------------
# Owner: /broadcast
# ---------------------------------------------------------------------------
@bot.on_message(filters.command("broadcast") & OWNER_FILTER)
async def broadcast_command(client, message: Message):
    if len(message.command) < 2 and not message.reply_to_message:
        return await message.reply_text(
            f"❌ {smallcaps_title('broadcast ke liye message do')}!\nExample: `/broadcast Hello everyone`"
        )

    text = message.text.split(None, 1)[1] if len(message.command) > 1 else None
    users = await db.get_all_users()
    status = await message.reply_text(f"📢 {smallcaps_title('broadcasting to')} {len(users)} {smallcaps_title('users')}...")

    sent, failed = 0, 0
    for uid in users:
        try:
            if message.reply_to_message:
                await message.reply_to_message.copy(uid)
            else:
                await bot.send_message(uid, text)
            sent += 1
        except Exception:
            failed += 1

    await status.edit_text(
        f"✅ {smallcaps_title('broadcast done')}.\n{smallcaps_title('sent')}: {sent}\n{smallcaps_title('failed')}: {failed}"
    )


# ---------------------------------------------------------------------------
# /id — user aur chat id batao
# ---------------------------------------------------------------------------
@bot.on_message(filters.command("id"))
async def id_command(client, message: Message):
    user_id = message.from_user.id if message.from_user else "Unknown"
    lines = [f"👤 **{smallcaps_title('your id')}:** `{user_id}`"]
    if message.chat.type != "private":
        lines.append(f"👥 **{smallcaps_title('chat id')}:** `{message.chat.id}`")
    if message.reply_to_message and message.reply_to_message.from_user:
        lines.append(f"↩️ **{smallcaps_title('replied user id')}:** `{message.reply_to_message.from_user.id}`")
    await message.reply_text("\n".join(lines))


# Next Gen: queue management and bounded, opt-in video playback.
@bot.on_message(filters.command("queue") & filters.group)
async def queue_command(client, message):
    await message.reply_text(_queue_text(message.chat.id))


@bot.on_message(filters.command("nowplaying") & filters.group)
async def nowplaying_command(client, message):
    track = q.get_now_playing(message.chat.id)
    if not track:
        return await message.reply_text("No active track.")
    await message.reply_text(_now_playing_caption(track))


@bot.on_message(filters.command(["shuffle", "remove"]) & filters.group)
@_serialized
async def queue_edit_command(client, message):
    cid = message.chat.id
    if not message.from_user or not await _can_control(client, cid, message.from_user.id):
        return await message.reply_text(NOT_YOUR_REQUEST_TEXT)
    items = q.get_queue(cid)
    if message.command[0].lower() == "shuffle":
        random.shuffle(items)
        return await message.reply_text("Queue shuffled.")
    try:
        index = int(message.command[1])
        if not 1 <= index <= len(items):
            raise ValueError
    except (ValueError, IndexError):
        return await message.reply_text("Use /remove 1 (a valid queue position).")
    q.dispose(items.pop(index - 1))
    await message.reply_text("Removed from queue.")


@bot.on_message(filters.command(["vplay", "vplayforce", "playfile"]) & filters.group)
@_serialized
async def vplay_command(client, message):
    cid = message.chat.id
    if not runtime.assistant_ready:
        return await message.reply_text(ASSISTANT_UNAVAILABLE_TEXT)
    if not message.from_user or not await _is_group_admin(client, cid, message.from_user.id):
        return await message.reply_text(ADMIN_ONLY_TEXT)
    audio_mode = message.command[0].lower() == "playfile"
    force = message.command[0].lower() == "vplayforce"
    reply = message.reply_to_message
    media = (reply.audio if audio_mode else reply.video) if reply else None
    if not audio_mode and len(message.command) > 1:
        query = message.text.split(None, 1)[1][:100]
        try:
            matches = await db.find_videos(query)
        except Exception:
            matches = []
        if not matches:
            try:
                matches = await cv.search(query)
            except Exception:
                return await message.reply_text("Online video catalogue unavailable. Try again or reply to an authorized video with /vplay.")
        if not matches:
            return await message.reply_text("No matching public-domain/CC0 music video under 20 MB. Try /vsearch or an owner-registered video.")
        return await _play_local_media(message, message.from_user, matches[0], False, force=force)
    if not media:
        return await message.reply_text("Use /vplay name for the registered video library, or reply to a video with /vplay or an audio file with /playfile.")
    try:
        entry = vl.media_entry(media, media.file_name or ("Group audio" if audio_mode else "Group video"))
    except ValueError as exc:
        return await message.reply_text(str(exc))
    await _play_local_media(message, message.from_user, entry, audio_mode, force=force)


async def _play_local_media(message, user, entry, audio_mode=False, force=False):
    cid = message.chat.id
    if not runtime.assistant_ready:
        return await message.reply_text(ASSISTANT_UNAVAILABLE_TEXT)
    if q.is_playing(cid) and (not force or not su.is_catalogue(q.get_now_playing(cid))):
        return await message.reply_text("Stop the current local media first. /vplayforce can replace catalogue audio.")
    if not q.reserve_video(cid):
        return await message.reply_text("Local media capacity reached; retry later.")
    track = None
    path = None
    try:
        joined, reason = await ensure_assistant_in_chat(cid)
        if not joined:
            return await message.reply_text(ASSISTANT_UNAVAILABLE_TEXT if reason == "assistant_unavailable" else ASSISTANT_FLOOD_TEXT if reason == "flood_wait" else ASSISTANT_NOT_JOINED_TEXT)
        with tempfile.NamedTemporaryFile(prefix="ananya-", suffix=".audio" if audio_mode else ".mp4", delete=False) as f:
            path = f.name
        async with _video_slots:
            if entry.get("source") == "commons":
                await cv.download(entry, path)
                seconds = await cv.probe(path)
            else:
                downloaded = await asyncio.wait_for(bot.download_media(entry["file_id"], file_name=path), timeout=90)
                if not downloaded or not 0 < os.path.getsize(path) <= vl.MAX_BYTES:
                    return await message.reply_text("Media could not be prepared.")
                seconds = entry["duration"]
        track = {"id": entry["unique_id"], "title": entry["title"],
                 "duration": f"{seconds // 60}:{seconds % 60:02d}",
                 "channel": "Telegram audio" if audio_mode else ("Wikimedia Commons · " + entry["license"] if entry.get("source") == "commons" else "Video library"),
                 "source_page": entry.get("source_page"),
                 "mode": "local_audio" if audio_mode else "video",
                 "stream_url": path, "local_path": path, "video_chat_id": cid,
                 "requested_by_id": user.id, "requested_by": user.mention}
        await _start_playing(cid, track, message)
    except cv.MediaError as exc:
        await message.reply_text(str(exc))
    except Exception as exc:
        LOGGER.warning("Local media playback failed (%s)", type(exc).__name__)
        await message.reply_text("Media could not be started. Check the active group call and file.")
    finally:
        if track is None or q.get_now_playing(cid) is not track:
            if track:
                q.dispose(track)
            else:
                q.release_video(cid)
                if path:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass


@bot.on_message(filters.command(["addvideo", "delvideo"]) & OWNER_FILTER & filters.private)
async def library_edit(client, message):
    if len(message.command) < 2:
        return await message.reply_text("Reply to a video you own or are licensed to stream with /addvideo name. Remove using /delvideo name.")
    title = message.text.split(None, 1)[1]
    try:
        key = vl.title_key(title)
        if message.command[0].lower() == "delvideo":
            removed = await db.delete_video(key)
            return await message.reply_text("Video removed." if removed else "No exact title found.")
        media = message.reply_to_message.video if message.reply_to_message else None
        if not media:
            return await message.reply_text("Reply to an authorized Telegram video with /addvideo name.")
        entry = vl.media_entry(media, title)
        await db.save_video(entry)
        await message.reply_text("Video registered: " + escape(entry["title"]))
    except ValueError as exc:
        await message.reply_text(str(exc))
    except Exception:
        await message.reply_text("Video library update failed.")


@bot.on_message(filters.command("vsearch"))
async def video_search(client, message):
    if len(message.command) < 2 or not message.from_user:
        return await message.reply_text("Use /vsearch name to search registered videos.")
    query = message.text.split(None, 1)[1][:100]
    try:
        matches = await db.find_videos(query)
    except Exception:
        matches = []
    if len(matches) < 8:
        try:
            matches += await cv.search(query, limit=8-len(matches))
        except Exception:
            if not matches:
                return await message.reply_text("Online video catalogue unavailable.")
    if not matches:
        return await message.reply_text("No matching registered or public-domain music videos.")
    lines = ["<b>Ananya Music · VIDEO DISCOVERY</b>"]
    for i, entry in enumerate(matches, 1):
        source = entry.get("license", "Registered")
        lines.append(f"{i}. {escape(entry['title'][:100])} · {escape(source)}")
    markup = None
    if message.chat.type != "private":
        key = _video_choices.put(message.chat.id, message.from_user.id, matches)
        markup = InlineKeyboardMarkup([[_btn(f"Video {i+1} · {entry['title'][:35]}", callback_data=f"vpick:{key}:{i}")] for i, entry in enumerate(matches)])
    await send_menu(message, "\n".join(lines), markup)


@bot.on_callback_query(filters.regex("^vpick:"))
@_serialized
async def video_pick(client, cq):
    cid = cq.message.chat.id
    if not await _is_group_admin(client, cid, cq.from_user.id):
        return await cq.answer(ADMIN_ONLY_TEXT, show_alert=True)
    try:
        _, key, idx = cq.data.split(":")
        entry = _video_choices.take(key, cid, cq.from_user.id, int(idx))
        # Re-read from Mongo so a deleted registration cannot be played through a stale button.
        if entry and entry.get("source") == "commons":
            current = await cv.refresh(entry["pageid"])
        else:
            current = await db.get_video(entry["_id"]) if entry else None
    except Exception:
        current = None
    if not current:
        return await cq.answer("Selection expired or removed.", show_alert=True)
    await cq.answer("Selected")
    await _play_local_media(cq.message, cq.from_user, current)


@bot.on_message(filters.command("search"))
async def search_command(client, message):
    if len(message.command) < 2:
        return await message.reply_text("Use /search song name")
    results = await search_tracks(message.text.split(None, 1)[1][:160], 8)
    if not results:
        return await message.reply_text("No catalogue results.")
    lines = ["<b>Ananya Music · DISCOVER</b>"]
    for i, track in enumerate(results, 1):
        lines.append(f"{i}. {escape(track['title'][:80])} · {escape(track['duration'])}")
    if message.chat.type == "private" or not message.from_user:
        lines.append("Use /play with the desired title in a group.")
        return await send_menu(message, "\n".join(lines))
    token = _search_choices.put(message.chat.id, message.from_user.id, results)
    keyboard = InlineKeyboardMarkup([[_btn(f"Play {i+1} · {track['title'][:35]}", callback_data=f"pick:{token}:{i}")] for i, track in enumerate(results)])
    lines.append("Tap a result to request that song (search requester only).")
    await send_menu(message, "\n".join(lines), keyboard)


@bot.on_message(filters.command(["loop", "autoplay", "move", "clearqueue", "sleep"]) & filters.group)
@_serialized
async def studio_command(client, message):
    cid = message.chat.id
    if not message.from_user or not await _is_group_admin(client, cid, message.from_user.id):
        return await message.reply_text(ADMIN_ONLY_TEXT)
    cmd = message.command[0].lower()
    args = message.command[1:]
    if cmd == "loop":
        return await message.reply_text("Repeat one: " + ("ON" if q.toggle_loop(cid) else "OFF"))
    if cmd == "autoplay":
        if len(args) != 1 or args[0].lower() not in ("on", "off"):
            return await message.reply_text("Autoplay: " + ("ON" if await db.get_autoplay(cid) else "OFF") + ". Use /autoplay on or /autoplay off.")
        try:
            await db.set_autoplay_strict(cid, args[0].lower() == "on")
        except Exception:
            return await message.reply_text("Settings could not be saved.")
        return await message.reply_text("Autoplay: " + args[0].upper())
    if cmd == "clearqueue":
        for track in q.get_queue(cid)[:]:
            q.dispose(track)
        q.get_queue(cid).clear()
        return await message.reply_text("Upcoming queue cleared.")
    if cmd == "move":
        try:
            old, new = map(int, args)
            q.move(cid, old, new)
        except (ValueError, IndexError):
            return await message.reply_text("Use /move 3 1 with valid queue positions.")
        return await message.reply_text("Track moved.")
    if cmd == "sleep":
        if not args or len(args) != 1:
            return await message.reply_text("Use /sleep 30 or /sleep off.")
        if args[0].lower() != "off":
            try:
                minutes = int(args[0])
                if not 1 <= minutes <= 180:
                    raise ValueError
            except ValueError:
                return await message.reply_text("Choose 1–180 minutes.")
        old_task = _sleep_tasks.pop(cid, None)
        if old_task:
            old_task.cancel()
        if args[0].lower() == "off":
            return await message.reply_text("Sleep timer cancelled.")
        if not q.is_playing(cid):
            return await message.reply_text("Start playback first.")
        async def finish():
            try:
                await asyncio.sleep(minutes * 60)
                async with _chat_locks.setdefault(cid, asyncio.Lock()):
                    if q.is_playing(cid):
                        try:
                            await call_py.leave_group_call(cid)
                        finally:
                            q.clear(cid)
                            progress.clear(cid)
                            _active_cards.pop(cid, None)
                        await bot.send_message(cid, "Sleep timer ended playback.")
            except asyncio.CancelledError:
                pass
            except Exception:
                LOGGER.warning("Sleep timer failed")
            finally:
                if _sleep_tasks.get(cid) is asyncio.current_task():
                    _sleep_tasks.pop(cid, None)
        _sleep_tasks[cid] = asyncio.create_task(finish())
        await message.reply_text(f"Sleep timer: {minutes} minutes.")


@bot.on_message(filters.command(["favourites", "favorites", "clearfavourites"]) & filters.private)
async def favourites_command(client, message):
    if not message.from_user:
        return
    try:
        if message.command[0].lower() == "clearfavourites":
            await db.clear_favourites(message.from_user.id)
            return await message.reply_text("Your saved songs were deleted.")
        items = await db.get_favourites(message.from_user.id)
        lines = ["<b>Ananya Music · MY LIBRARY</b>"]
        for i, item in enumerate(items[:25], 1):
            lines.append(f"{i}. {escape(item['title'][:90])}")
        if not items:
            lines.append("No saved songs. Tap Save on an audio player.")
        lines.append("To clear your library, use /clearfavourites.")
        await message.reply_text("\n".join(lines))
    except Exception:
        await message.reply_text("Library temporarily unavailable.")


# Owner-only bounded live monitor. Linux cgroup counters include ffmpeg children.
_monitor_task = None
_monitor_message = None

def _monitor_read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read(16384).strip()
    except (OSError, ValueError):
        return ""

def _monitor_number(path):
    try:
        return int(_monitor_read(path))
    except ValueError:
        return None

def _monitor_sample():
    cpu = None
    for line in _monitor_read("/sys/fs/cgroup/cpu.stat").splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[0] == "usage_usec":
            try:
                cpu = int(fields[1]) / 1e6
            except ValueError:
                pass
    if cpu is None:
        value = _monitor_number("/sys/fs/cgroup/cpuacct/cpuacct.usage")
        if value is not None:
            cpu = value / 1e9
    quota = None
    fields = _monitor_read("/sys/fs/cgroup/cpu.max").split()
    try:
        if len(fields) == 2 and fields[0] != "max":
            quota = int(fields[0]) / int(fields[1])
        else:
            a = _monitor_number("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")
            b = _monitor_number("/sys/fs/cgroup/cpu/cpu.cfs_period_us")
            if a and b and a > 0:
                quota = a / b
    except (ValueError, ZeroDivisionError):
        pass
    ram = _monitor_number("/sys/fs/cgroup/memory.current")
    limit = _monitor_number("/sys/fs/cgroup/memory.max")
    if ram is None:
        ram = _monitor_number("/sys/fs/cgroup/memory/memory.usage_in_bytes")
        limit = _monitor_number("/sys/fs/cgroup/memory/memory.limit_in_bytes")
    if limit is not None and (limit <= 0 or limit >= 2**60):
        limit = None
    rx = tx = 0
    interfaces = 0
    for line in _monitor_read("/proc/self/net/dev").splitlines():
        if ":" not in line:
            continue
        name, data = line.split(":", 1)
        if name.strip() == "lo":
            continue
        parts = data.split()
        try:
            rx += int(parts[0])
            tx += int(parts[8])
            interfaces += 1
        except (IndexError, ValueError):
            pass
    disk = None
    try:
        info = os.statvfs("/tmp")
        disk = (info.f_blocks * info.f_frsize, info.f_bavail * info.f_frsize)
    except OSError:
        pass
    return {"t":time.monotonic(), "cpu":cpu, "quota":quota, "ram":ram, "limit":limit,
            "rx":rx if interfaces else None, "tx":tx if interfaces else None, "disk":disk}

def _monitor_size(value):
    if value is None:
        return "N/A"
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    v = float(max(0, value))
    for unit in units[:-1]:
        if v < 1024:
            return f"{v:.1f} {unit}"
        v /= 1024
    return f"{v:.1f} TiB"

def _monitor_rate(now, old, key, elapsed):
    if now[key] is None or old is None or old[key] is None or elapsed <= 0:
        return "N/A"
    delta = now[key] - old[key]
    return _monitor_size(delta / elapsed) + "/s" if delta >= 0 else "N/A"

def _monitor_text(now, prev, latency, remaining):
    elapsed = now["t"] - prev["t"] if prev else 0
    cpu = "Sampling…"
    if prev and now["cpu"] is not None and prev["cpu"] is not None and elapsed > 0:
        used = max(0, now["cpu"] - prev["cpu"]) / elapsed
        cpu = f"{used:.3f} cores"
        if now["quota"] and now["quota"] > 0:
            cpu += f" · {100 * used / now['quota']:.1f}% quota"
    elif now["cpu"] is None:
        cpu = "N/A"
    ram = _monitor_size(now["ram"])
    if now["ram"] is not None and now["limit"]:
        ram += f" / {_monitor_size(now['limit'])} · {100*now['ram']/now['limit']:.1f}%"
    disk = "N/A"
    if now["disk"]:
        disk = f"{_monitor_size(now['disk'][1])} free / {_monitor_size(now['disk'][0])}"
    counts = q.counts()
    state = runtime.snapshot()
    return (
        "<b>ANANYA MUSIC · LIVE SYSTEM</b>\n"
        "━━━━━━━━━━━━━━━━\n"
        f"Bot: {'ONLINE' if state['bot'] else 'STARTING'}\n"
        f"Playback: {'READY' if state['assistant'] else 'UNAVAILABLE'}\n"
        f"Uptime: {format_uptime(time.monotonic()-START_TIME)}\n"
        f"Ping: {latency} ms (Telegram message RTT)\n\n"
        f"<b>CPU</b> {cpu}\n"
        f"<b>RAM</b> {ram}\n"
        f"<b>Disk</b> {disk}\n\n"
        "<b>Container network</b>\n"
        f"↓ {_monitor_rate(now,prev,'rx',elapsed)} · total {_monitor_size(now['rx'])}\n"
        f"↑ {_monitor_rate(now,prev,'tx',elapsed)} · total {_monitor_size(now['tx'])}\n"
        f"Players: {counts['playing']} · Queued: {counts['queued']}\n"
        f"Updated: {time.strftime('%H:%M:%S UTC', time.gmtime())}\n"
        f"Live: {remaining}s remaining · updates every 5s\n"
        "Network totals are interface counters, not monthly billing usage."
    )

def _monitor_buttons(live=True):
    return InlineKeyboardMarkup([[
        _btn("↻ Restart live", callback_data="sysmon_start", style="success"),
        _btn("■ Stop live", callback_data="sysmon_stop", style="danger")
    ]] if live else [[_btn("▶ Start live", callback_data="sysmon_start", style="success")]])

def _monitor_is_owner(event):
    user = getattr(event, "from_user", None)
    message = getattr(event, "message", None) or event
    chat = getattr(message, "chat", None)
    return bool(config.OWNER_ID and user and user.id == config.OWNER_ID and chat and chat.id == config.OWNER_ID)

async def _monitor_loop(sent, latency):
    global _monitor_task, _monitor_message
    last = None
    try:
        for n in range(25):
            sample = _monitor_sample()
            await sent.edit_text(_monitor_text(sample, last, latency, 120-n*5),
                                 reply_markup=_monitor_buttons(n < 24))
            last = sample
            if n < 24:
                await asyncio.sleep(5)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        LOGGER.warning("Live monitor ended: %s", type(exc).__name__)
    finally:
        if _monitor_task is asyncio.current_task():
            _monitor_task = None
            _monitor_message = None

async def _monitor_start(message):
    global _monitor_task, _monitor_message
    if _monitor_task and not _monitor_task.done():
        _monitor_task.cancel()
        await asyncio.gather(_monitor_task, return_exceptions=True)
    start = time.monotonic()
    sent = await message.reply_text("Ananya Music · sampling live system…")
    latency = int((time.monotonic()-start)*1000)
    _monitor_message = sent
    _monitor_task = asyncio.create_task(_monitor_loop(sent, latency))

@bot.on_callback_query(filters.regex("^sysmon_(start|stop)$"))
async def system_monitor_callback(client, cq):
    global _monitor_task, _monitor_message
    if not _monitor_is_owner(cq):
        return await cq.answer("Owner only. Open private chat.", show_alert=True)
    if cq.data == "sysmon_start":
        await cq.answer("Starting live monitor")
        return await _monitor_start(cq.message)
    if _monitor_task and _monitor_message and cq.message.id == _monitor_message.id:
        _monitor_task.cancel()
        await asyncio.gather(_monitor_task, return_exceptions=True)
        await cq.message.edit_text("Ananya Music · Live monitor stopped.", reply_markup=_monitor_buttons(False))
        return await cq.answer("Stopped")
    await cq.answer("This monitor is no longer running.")

@bot.on_message(filters.command(["status", "ping"]))
async def health_command(client, message):
    if message.command[0].lower() == "ping":
        if not _monitor_is_owner(message):
            return await message.reply_text("Live system is owner-only in private chat.")
        return await _monitor_start(message)
    state = runtime.snapshot()
    text = ("<b>Ananya Music · STATUS</b>\n"
            "Version: V3.4 Video Discovery\n"
            f"Bot: {'ONLINE' if state['bot'] else 'STARTING'}\n"
            f"Playback: {'READY' if state['assistant'] else 'UNAVAILABLE'}\n"
            f"Uptime: {format_uptime(time.monotonic()-START_TIME)}")
    if not state["assistant"]:
        text += "\nAssistant: " + escape(state["assistant_error"])
    await message.reply_text(text)


@bot.on_callback_query(filters.regex("^pick:"))
@_serialized
async def search_pick(client, cq):
    try:
        _, token, idx = cq.data.split(":")
        track = _search_choices.take(token, cq.message.chat.id, cq.from_user.id, int(idx))
    except (ValueError, AttributeError):
        track = None
    if not track:
        return await cq.answer("Search expired or not yours. Search again.", show_alert=True)
    await cq.answer("Selected")
    try:
        await cq.message.edit_reply_markup(None)
    except Exception:
        pass
    await _request_catalogue(cq.message, selected=track, requester_user=cq.from_user)


@bot.on_message(filters.command("replay") & filters.group)
@_serialized
async def replay_command(client, message):
    cid = message.chat.id
    if not message.from_user or not await _can_control(client, cid, message.from_user.id):
        return await message.reply_text(NOT_YOUR_REQUEST_TEXT)
    track = q.get_now_playing(cid)
    if not track or not runtime.assistant_ready:
        return await message.reply_text("No ready player.")
    try:
        if su.is_catalogue(track):
            track["stream_url"] = await get_stream_url(track["id"])
        await call_py.change_stream(cid, _stream(track))
        q.set_state(cid, "playing")
        progress.replay(cid)
        await message.reply_text("Replaying current track.")
    except Exception:
        await message.reply_text("Replay unavailable.")


@bot.on_message(filters.command("settings") & filters.group)
async def settings_command(client, message):
    cid = message.chat.id
    await message.reply_text(
        "<b>Ananya Music · GROUP STUDIO</b>\n"
        f"Autoplay: {'ON' if await db.get_autoplay(cid) else 'OFF'}\n"
        f"Loop: {'ON' if q.is_looping(cid) else 'OFF'}\n"
        f"DJ mode: {'ON' if await db.get_djmode(cid) else 'OFF'}\n"
        f"Queue: {len(q.get_queue(cid))}/30\n"
        f"Sleep timer: {'ON' if cid in _sleep_tasks else 'OFF'}\n"
        "Admin controls: /autoplay on or off, /loop, /sleep, /playnext."
    )


@bot.on_message(filters.command("stats") & OWNER_FILTER & filters.private)
async def stats_command(client, message):
    try:
        counts = await db.get_counts()
    except Exception:
        return await message.reply_text("Database unavailable.")
    state = q.counts()
    await message.reply_text(
        "<b>Ananya Music · OWNER DASHBOARD</b>\n"
        f"Registered users: {counts['users']}\n"
        f"Registered groups: {counts['groups']}\n"
        f"Active players: {state['playing']}\n"
        f"Queued tracks: {state['queued']}\n"
        f"Local media slots: {state['local']}/2\n"
        f"Playback: {'READY' if runtime.assistant_ready else 'UNAVAILABLE'}"
    )


@bot.on_message(filters.command("history") & filters.group)
async def history_command(client, message):
    items = list(reversed(_history.get(message.chat.id, [])))
    lines = ["<b>Ananya Music · RECENT PLAYBACK</b>"]
    lines.extend(f"{i}. {'Video' if video else 'Audio'} · {escape(title)}" for i, (_, title, video) in enumerate(items, 1))
    await message.reply_text("\n".join(lines) if items else "No playback history in this process.")


@bot.on_message(filters.command(["djmode", "playmode"]) & filters.group)
@_serialized
async def djmode_command(client, message):
    cid = message.chat.id
    if not message.from_user or not await _is_group_admin(client, cid, message.from_user.id):
        return await message.reply_text(ADMIN_ONLY_TEXT)
    if len(message.command) == 1:
        return await message.reply_text("Mode: " + ("DJ" if await db.get_djmode(cid) else "OPEN") + ". Use /playmode dj or /playmode open.")
    choice = {"dj":"on", "open":"off", "on":"on", "off":"off"}.get(message.command[1].lower())
    if len(message.command) != 2 or not choice:
        return await message.reply_text("Use /playmode dj or /playmode open, or /djmode on/off.")
    try:
        await db.set_djmode(cid, choice == "on")
    except Exception:
        return await message.reply_text("Settings could not be saved.")
    await message.reply_text("DJ mode: " + choice.upper())


@bot.on_message(filters.command(["auth", "unauth", "authlist"]) & filters.group)
@_serialized
async def auth_command(client, message):
    cid = message.chat.id
    if not message.from_user or not await _is_group_admin(client, cid, message.from_user.id):
        return await message.reply_text(ADMIN_ONLY_TEXT)
    cmd = message.command[0].lower()
    try:
        if cmd == "authlist":
            ids = await db.list_djs(cid)
            lines = [f"{i+1}. <code>{uid}</code>" for i, uid in enumerate(ids[:50])]
            return await message.reply_text("<b>Authorized DJs</b>\n" + ("\n".join(lines) if lines else "None"))
        target = message.reply_to_message.from_user if message.reply_to_message else None
        if not target or target.is_bot:
            return await message.reply_text("Reply to a group member using /auth or /unauth.")
        if cmd == "auth":
            member = await client.get_chat_member(cid, target.id)
            if member.status not in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
                return await message.reply_text("Target must be a current group member.")
            if len(await db.list_djs(cid)) >= 50 and not await db.is_authorized_dj(cid, target.id):
                return await message.reply_text("DJ limit: 50 per group.")
            await db.set_authorized_dj(cid, target.id, True)
            return await message.reply_text("DJ access granted.")
        await db.set_authorized_dj(cid, target.id, False)
        await message.reply_text("DJ access removed.")
    except Exception:
        await message.reply_text("Could not update DJ access.")


@bot.on_message(filters.command(["activevc", "activev"]) & OWNER_FILTER & filters.private)
async def active_command(client, message):
    totals = q.active_counts()
    await message.reply_text(
        "<b>Ananya Music · ACTIVE STREAMS</b>\n"
        f"Audio: {totals['audio']}\nVideo: {totals['video']}\n"
        f"Paused: {totals['paused']}\nQueued: {q.counts()['queued']}\n"
        "Process-local player state; not a live Telegram call census."
    )


@bot.on_message(filters.command("player") & filters.group)
@_serialized
async def player_command(client, message):
    cid = message.chat.id
    track = q.get_now_playing(cid)
    if not track:
        return await message.reply_text("No active track.")
    if not message.from_user or not await _can_control(client, cid, message.from_user.id):
        return await message.reply_text(_now_playing_caption(track))
    elapsed = progress.elapsed(cid)
    total = duration_to_seconds(track.get("duration"))
    caption = _now_playing_caption(track)
    if total > 0:
        caption += "\n\n" + progress.render_bar(min(elapsed, total), total)
    sent = await message.reply_text(caption, reply_markup=_controls_keyboard())
    _active_cards[cid] = sent.id
    progress.start_updater(cid, sent, lambda: _now_playing_caption(track), _controls_keyboard, track["id"], total)
