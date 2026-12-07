"""Join only permitted groups. Stop retries on invalid or disconnected sessions."""
from pyrogram.errors import UserNotParticipant, UserAlreadyParticipant, FloodWait, ChatAdminRequired
import runtime_state as runtime
from clients import bot, assistant, LOGGER

def fatal(exc):
    code = runtime.error_code(exc)
    if code in ("AUTH_KEY_DUPLICATED", "AUTH_KEY_UNREGISTERED", "SESSION_REVOKED", "SESSION_EXPIRED", "DISCONNECTED"):
        runtime.fail_assistant(exc)
        LOGGER.error("Assistant unavailable: %s", code)
        return True
    return False

async def is_assistant_in_chat(chat_id):
    if not runtime.assistant_ready:
        return False
    try:
        await assistant.get_chat_member(chat_id, "me")
        return True
    except UserNotParticipant:
        return False
    except Exception as exc:
        if fatal(exc):
            return False
        if isinstance(exc, FloodWait):
            raise
        if isinstance(exc, ValueError) and "Peer id invalid" in str(exc):
            try:
                async for _ in assistant.get_dialogs():
                    pass
                await assistant.get_chat_member(chat_id, "me")
                return True
            except Exception as retry:
                fatal(retry)
                if isinstance(retry, FloodWait):
                    raise
        return False

async def ensure_assistant_in_chat(chat_id):
    if not runtime.assistant_ready:
        return False, "assistant_unavailable"
    try:
        if await is_assistant_in_chat(chat_id):
            return True, ""
        if not runtime.assistant_ready:
            return False, "assistant_unavailable"
        chat = await bot.get_chat(chat_id)
        if chat.username:
            try:
                await assistant.join_chat(chat.username)
                return True, ""
            except UserAlreadyParticipant:
                return True, ""
            except FloodWait:
                raise
            except Exception as exc:
                if fatal(exc):
                    return False, "assistant_unavailable"
        link = getattr(chat, "invite_link", None) or await bot.export_chat_invite_link(chat_id)
        if link:
            await assistant.join_chat(link)
            return True, ""
    except UserAlreadyParticipant:
        return True, ""
    except FloodWait:
        return False, "flood_wait"
    except ChatAdminRequired:
        return False, "manual_needed"
    except Exception as exc:
        if fatal(exc):
            return False, "assistant_unavailable"
        LOGGER.warning("Assistant group join unavailable (%s)", type(exc).__name__)
    return False, "manual_needed"
