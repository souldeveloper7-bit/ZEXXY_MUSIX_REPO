"""Local playback authorization rules, independent of Telegram transport."""

def may_control(privileged, restricted, user_id, track):
    if not user_id:
        return False
    return bool(privileged or (not restricted and track and track.get("requested_by_id") == user_id))
