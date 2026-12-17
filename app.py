import asyncio
import threading

import aiohttp
import uvicorn
from fastapi import FastAPI
from pyrogram import idle
from pyrogram.types import BotCommand

import config
import db
import botstate
import runtime_state as runtime
from clients import bot, assistant, call_py, LOGGER

# Handlers register karne ke liye import karna zaroori hai
import play  # noqa: F401
import playlists  # noqa: F401
from branding import sync_bot_name

web = FastAPI()


@web.get("/")
async def root():
    return {"status": "ready" if runtime.bot_ready and runtime.assistant_ready else "degraded", **runtime.snapshot()}


def run_web():
    uvicorn.run(web, host="0.0.0.0", port=config.PORT, log_level="warning")


async def keep_alive():
    """
    Render free web services 15 min inactivity ke baad sula deta hai.
    Isliye bot khud apne hi URL ko periodically ping karta rehta hai taaki
    process kabhi offline na ho. RENDER_EXTERNAL_URL Render khud provide
    karta hai deploy ke time, isko manually set karne ki zaroorat nahi.
    """
    if not config.RENDER_EXTERNAL_URL:
        LOGGER.info("RENDER_EXTERNAL_URL set nahi hai — keep-alive ping skip ho raha hai.")
        return

    async with aiohttp.ClientSession() as session:
        while True:
            try:
                async with session.get(config.RENDER_EXTERNAL_URL, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                    LOGGER.info(f"Keep-alive ping: {resp.status}")
            except Exception as e:
                LOGGER.warning(f"Keep-alive ping fail: {e}")
            # Pehle ping turant, uske baad har PING_INTERVAL seconds par —
            # Render free tier ~15 min inactivity ke baad sula deta hai, isliye
            # start hote hi ping zaroori hai, sirf sleep ke baad nahi.
            await asyncio.sleep(config.PING_INTERVAL)


async def register_bot_commands():
    """Bot commands set karta hai taaki group mein '/' likhne par menu dikhe."""
    try:
        await bot.set_bot_commands(
            [
                BotCommand("start", "Bot ko start karo"),
                BotCommand("play", "Play audio"),
                BotCommand("addplaylist", "Create playlist from comma-separated songs"),
                BotCommand("appendplaylist", "Add songs to an existing playlist"),
                BotCommand("playlist", "Play personal 3-digit playlist"),
                BotCommand("myplaylists", "List saved playlists"),
                BotCommand("delplaylist", "Delete playlist by code"),
                BotCommand("playnext", "Priority request (admin or DJ)"),
                BotCommand("playforce", "Replace current audio (admin or DJ)"),
                BotCommand("vplayforce", "Replace catalogue audio with video (admin)"),
                BotCommand("player", "Refresh playback controls"),
                BotCommand("auth", "Grant DJ access (admin reply)"),
                BotCommand("unauth", "Remove DJ access (admin reply)"),
                BotCommand("authlist", "List DJs (admin)"),
                BotCommand("playmode", "Open or DJ mode (admin)"),
                BotCommand("playfile", "Reply to audio (admin)"),
                BotCommand("replay", "Replay current track"),
                BotCommand("settings", "Group studio settings"),
                BotCommand("vplay", "Search music videos or reply (admin)"),
                BotCommand("vsearch", "Search registered videos"),
                BotCommand("history", "Recent group playback"),
                BotCommand("djmode", "Admin-only requests on or off"),
                BotCommand("queue", "View upcoming tracks"),
                BotCommand("shuffle", "Shuffle queue"),
                BotCommand("remove", "Remove queued track"),
                BotCommand("nowplaying", "Current track"),
                BotCommand("help", "Music studio commands"),
                BotCommand("status", "Bot and playback readiness"),
                BotCommand("ping", "Check bot response"),
                BotCommand("search", "Browse music catalogue"),
                BotCommand("loop", "Repeat current track"),
                BotCommand("autoplay", "Toggle Auto DJ"),
                BotCommand("move", "Move queue entry"),
                BotCommand("clearqueue", "Clear upcoming tracks"),
                BotCommand("sleep", "Set sleep timer"),
                BotCommand("favourites", "Private saved songs"),
                BotCommand("clearfavourites", "Delete private saved songs"),
                BotCommand("skip", "Agla gaana"),
                BotCommand("pause", "Pause karo"),
                BotCommand("resume", "Resume karo"),
                BotCommand("stop", "Band karo"),
                BotCommand("reload", "Bot ko refresh karo (admin only)"),
                BotCommand("id", "Apni/group ki ID dekho"),
            ]
        )
    except Exception as e:
        LOGGER.warning(f"Bot commands set nahi ho paye: {e}")


async def main():
    keep_alive_task = None
    try:
        await bot.start()
        runtime.bot_ready = True
        LOGGER.info("Ananya Music bot started")
        await sync_bot_name()
        try:
            botstate.set_enabled(await db.get_bot_status())
        except Exception:
            LOGGER.warning("Could not load saved bot state")
        await register_bot_commands()
        try:
            # Render rolls out a replacement before stopping the old instance.
            # Give the old Telegram assistant time to disconnect before using its session.
            if config.RENDER_EXTERNAL_URL:
                await asyncio.sleep(70)
            await assistant.start()
            LOGGER.info("Assistant connected")
            try:
                async for _ in assistant.get_dialogs():
                    pass
            except Exception as exc:
                if runtime.error_code(exc) != "UNAVAILABLE":
                    raise
                LOGGER.warning("Assistant dialog cache could not be refreshed")
            await call_py.start()
            runtime.assistant_ready = True
            runtime.assistant_error = ""
            LOGGER.info("Playback engine ready")
        except Exception as exc:
            runtime.fail_assistant(exc)
            LOGGER.error("Playback unavailable: %s. Bot menus remain available.", runtime.assistant_error)
            try:
                if assistant.is_connected:
                    await assistant.stop()
            except Exception:
                pass
        if config.LOG_GROUP_ID:
            try:
                await bot.send_message(config.LOG_GROUP_ID,
                    "Ananya Music Next Gen: bot online. Playback " +
                    ("ready." if runtime.assistant_ready else "unavailable: " + runtime.assistant_error))
            except Exception:
                LOGGER.warning("Could not send startup notification")
        keep_alive_task = asyncio.create_task(keep_alive())
        await idle()
    finally:
        runtime.bot_ready = False
        runtime.assistant_ready = False
        if keep_alive_task:
            keep_alive_task.cancel()
            await asyncio.gather(keep_alive_task, return_exceptions=True)
        for client in (assistant, bot):
            try:
                if client.is_connected:
                    await client.stop()
            except Exception:
                pass

if __name__ == "__main__":
    threading.Thread(target=run_web, daemon=True).start()
    asyncio.get_event_loop().run_until_complete(main())
