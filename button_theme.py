"""One consistent Telegram button theme; never changes callback actions."""
from pyrogram import enums, types

def style_for(action="", requested=None):
    if requested in ("success", "primary", "danger"):
        return requested
    if action in ("m_stop", "m_close") or action.startswith("delete:"):
        return "danger"
    if action in ("m_resume", "m_save", "playlist_menu") or action.startswith(("pick:", "vpick:", "plplay:")):
        return "success"
    return "primary"

def inline_button(text, style=None, **kwargs):
    color = style_for(kwargs.get("callback_data") or "", style)
    try:
        return types.InlineKeyboardButton(text, style=getattr(enums.ButtonStyle, color.upper()), **kwargs)
    except (AttributeError, TypeError):
        return types.InlineKeyboardButton(text, **kwargs)

def native_content(heading, lines, rows):
    # Use native in-body RichMessageButton rows when the installed layer supports them.
    blocks = [types.InputRichBlockSectionHeading(text=heading, size=2),
              types.InputRichBlockDivider()]
    blocks.extend(types.InputRichBlockParagraph(text=str(line)) for line in lines)
    for row in rows:
        buttons = []
        for item in row:
            kwargs = {k:item[k] for k in ("callback_data", "url") if k in item}
            if "copy_text" in item:
                kwargs["copy_text"] = item["copy_text"]["text"]
            color = style_for(item.get("callback_data", ""), item.get("style"))
            buttons.append(types.RichMessageButton(text=item["text"], style=getattr(enums.ButtonStyle, color.upper()), **kwargs))
        if buttons:
            blocks.append(types.InputRichBlockButtons(buttons=buttons, align="center"))
    return types.InputRichMessage(blocks=blocks)

def markup_rows(markup):
    if not markup:
        return []
    rows = []
    for row in markup.inline_keyboard:
        out = []
        for btn in row:
            item = {"text": btn.text}
            for key in ("callback_data", "url"):
                value = getattr(btn, key, None)
                if value is not None:
                    item[key] = value
            if len(item) == 1:
                continue
            style = getattr(btn, "style", None)
            item["style"] = style_for(item.get("callback_data", ""), getattr(style, "value", style))
            out.append(item)
        if out:
            rows.append(out)
    return rows
