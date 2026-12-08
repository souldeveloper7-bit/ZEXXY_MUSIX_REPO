"""Bot API 10.2 rich-message transport with safe legacy fallback."""
import aiohttp
from html import escape
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import config
from clients import LOGGER

def make_button(text, callback=None, style=None, copy=None, url=None):
    result = {"text": text}
    if callback is not None:
        result["callback_data"] = callback
    elif copy is not None:
        result["copy_text"] = {"text": copy}
    elif url is not None:
        result["url"] = url
    else:
        raise ValueError("Button action required")
    if style in ("primary", "success", "danger"):
        result["style"] = style
    return result

def fallback_markup(rows):
    result = []
    for row in rows:
        buttons = []
        for item in row:
            kwargs = {key: item[key] for key in ("callback_data", "url") if key in item}
            # Copy-text is optional; the code remains visible in the message.
            if not kwargs:
                continue
            if "style" in item:
                try:
                    buttons.append(InlineKeyboardButton(item["text"], style=item["style"], **kwargs))
                    continue
                except TypeError:
                    pass
            buttons.append(InlineKeyboardButton(item["text"], **kwargs))
        if buttons:
            result.append(buttons)
    return InlineKeyboardMarkup(result) if result else None

async def send_rich(message, heading, lines, rows=None):
    rows = rows or []
    blocks = [{"type": "heading", "size": 2, "text": heading}, {"type": "divider"}]
    blocks.extend({"type": "paragraph", "text": str(line)} for line in lines)
    payload = {"chat_id": message.chat.id, "rich_message": {"blocks": blocks},
               "reply_parameters": {"message_id": message.id, "allow_sending_without_reply": True}}
    if rows:
        payload["reply_markup"] = {"inline_keyboard": rows}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
            async with session.post("https://api.telegram.org/bot" + config.BOT_TOKEN + "/sendRichMessage",
                                    json=payload, allow_redirects=False) as response:
                result = await response.json(content_type=None)
                if response.status == 200 and result.get("ok"):
                    return True
                LOGGER.info("Rich message rejected (HTTP %s); using compatible UI", response.status)
    except Exception:
        # Never log a URL, response body, or exception containing the bot token.
        LOGGER.warning("Rich message unavailable; using compatible UI")
    body = "<b>" + escape(heading) + "</b>\n\n" + "\n".join(escape(str(line)) for line in lines)
    await message.reply_text(body, reply_markup=fallback_markup(rows))
    return False
