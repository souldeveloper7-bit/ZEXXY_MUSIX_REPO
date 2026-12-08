"""Bot API 10.2 rich-message transport with safe legacy fallback."""
import aiohttp
from html import escape
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import config
from clients import LOGGER, bot
from button_theme import inline_button, native_content, markup_rows, style_for
from html import unescape
import re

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
    result["style"] = style_for(callback or "", style)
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
            buttons.append(inline_button(item["text"], style=item.get("style"), **kwargs))
        if buttons:
            result.append(buttons)
    return InlineKeyboardMarkup(result) if result else None

async def send_rich(message, heading, lines, rows=None):
    rows = rows or []
    try:
        content = native_content(heading, lines, rows)
        sent = await message.reply_rich(content)
        if sent is not None:
            return True
    except Exception:
        LOGGER.info("Native rich blocks unavailable; using Bot API rich fallback")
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


def menu_parts(text):
    # Existing menu content is formatted HTML/Markdown; convert only known markup.
    cleaned = re.sub(r"</?(?:b|i|code|blockquote)(?: expandable)?>", "", text)
    cleaned = unescape(cleaned).replace("**", "").replace("`", "")
    lines = [line for line in cleaned.splitlines() if line.strip() and line.strip() != "━━━━━━━━━━━━━━━━"]
    return (lines[0], lines[1:]) if lines else ("Ananya Music", [])

async def send_menu(message, text, markup=None):
    heading, lines = menu_parts(text)
    return await send_rich(message, heading, lines, markup_rows(markup))

async def send_chat_menu(chat_id, text, markup=None):
    heading, lines = menu_parts(text)
    rows = markup_rows(markup)
    try:
        sent = await bot.send_rich_message(chat_id, native_content(heading, lines, rows))
        if sent is not None:
            return sent
    except Exception:
        LOGGER.info("Native welcome unavailable; using colored inline controls")
    return await bot.send_message(chat_id, text, reply_markup=markup, disable_web_page_preview=True)

async def edit_menu(message, text, markup=None):
    heading, lines = menu_parts(text)
    try:
        return await message.edit_text(rich_message=native_content(heading, lines, markup_rows(markup)))
    except Exception:
        LOGGER.info("Native menu edit unavailable; using colored inline controls")
        try:
            return await message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
        except Exception:
            return await send_menu(message, text, markup)
