"""Process-local readiness and safe error labels. No secrets in health responses."""
bot_ready = False
assistant_ready = False
assistant_error = "not_started"

def error_code(exc):
    value = str(exc).upper()
    for code in ("AUTH_KEY_DUPLICATED", "AUTH_KEY_UNREGISTERED", "SESSION_REVOKED", "SESSION_EXPIRED"):
        if code in value:
            return code
    if isinstance(exc, ConnectionError):
        return "DISCONNECTED"
    return "UNAVAILABLE"

def fail_assistant(exc):
    global assistant_ready, assistant_error
    assistant_ready = False
    assistant_error = error_code(exc)

def snapshot():
    return {"bot": bot_ready, "assistant": assistant_ready, "assistant_error": assistant_error}
