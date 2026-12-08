"""Synchronize the default Telegram bot display name without logging credentials."""
import aiohttp
from clients import LOGGER
import config

BOT_NAME = "Ananya Music"

async def sync_bot_name():
    try:
        root = "https://api.telegram.org/bot" + config.BOT_TOKEN
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.post(root + "/getMyName", json={}, allow_redirects=False) as response:
                current = await response.json(content_type=None)
                if response.status == 200 and current.get("ok") and current.get("result", {}).get("name") == BOT_NAME:
                    LOGGER.info("Telegram profile name verified: %s", BOT_NAME)
                    return True
            async with session.post(root + "/setMyName", json={"name": BOT_NAME}, allow_redirects=False) as response:
                result = await response.json(content_type=None)
                if response.status != 200 or not result.get("ok"):
                    LOGGER.warning("Telegram profile name update rejected (HTTP %s)", response.status)
                    return False
            async with session.post(root + "/getMyName", json={}, allow_redirects=False) as response:
                result = await response.json(content_type=None)
                verified = response.status == 200 and result.get("ok") and result.get("result", {}).get("name") == BOT_NAME
                if verified:
                    LOGGER.info("Telegram profile name verified: %s", BOT_NAME)
                    return True
                LOGGER.warning("Telegram profile name could not be verified")
                return False
    except Exception:
        LOGGER.warning("Telegram profile name sync unavailable; menus retain Ananya Music branding")
        return False
