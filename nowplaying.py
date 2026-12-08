"""Adaptive, bounded Now Playing artwork; no fake progress in the static image."""
import io
import asyncio
import aiohttp
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter
from clients import LOGGER

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans"
Image.MAX_IMAGE_PIXELS = 12_000_000

def font(size, bold=False):
    try:
        return ImageFont.truetype(FONT + ("-Bold.ttf" if bold else ".ttf"), size)
    except OSError:
        return ImageFont.load_default()

async def thumbnail(url):
    if not url or not url.startswith("https://"):
        return None
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
            async with session.get(url, allow_redirects=False) as resp:
                if resp.status != 200:
                    return None
                data = bytearray()
                async for chunk in resp.content.iter_chunked(65536):
                    data.extend(chunk)
                    if len(data) > 3_000_000:
                        return None
        with Image.open(io.BytesIO(data)) as im:
            im.thumbnail((800, 800))
            return im.convert("RGB")
    except Exception:
        return None

def render(base, title, duration):
    canvas = Image.new("RGB", (900, 480), "#101019")
    if base:
        bg = ImageOps.fit(base, canvas.size).filter(ImageFilter.GaussianBlur(32))
        canvas = Image.blend(canvas, bg, .23)
        accent = tuple(max(90, c) for c in base.resize((1, 1)).getpixel((0, 0)))
    else:
        accent = (172, 133, 255)
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle((36, 36, 864, 444), radius=30, outline=accent, width=2)
    d.text((64, 62), "Ananya Music / NEXT GEN", font=font(23, True), fill=accent)
    if base:
        art = ImageOps.fit(base, (278, 278))
        mask = Image.new("L", art.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, 277, 277), radius=24, fill=255)
        canvas.paste(art, (64, 119), mask)
    else:
        d.rounded_rectangle((64, 119, 342, 397), radius=24, fill="#26213b")
        for r in (100, 76, 50, 23):
            d.ellipse((203-r, 258-r, 203+r, 258+r), outline=accent, width=2)
    d.text((377, 131), "NOW STREAMING", font=font(21, True), fill=accent)
    f = font(33, True)
    words = str(title or "Untitled").split()
    lines = []
    line = ""
    for word in words:
        candidate = (line + " " + word).strip()
        if d.textlength(candidate, font=f) > 420:
            if line:
                lines.append(line)
            line = word
        else:
            line = candidate
    if line:
        lines.append(line)
    if not lines:
        lines = ["Untitled"]
    for i, item in enumerate(lines[:3]):
        while len(item) > 1 and d.textlength(item + "…", font=f) > 420:
            item = item[:-1]
        if i == 2 and len(lines) > 3:
            item += "…"
        d.text((377, 173+i*43), item, font=f, fill="#ffffff")
    d.text((377, 315), "DURATION  " + str(duration or "LIVE")[:20], font=font(23), fill="#d1cedc")
    for i, h in enumerate((12,22,38,24,48,32,17,35,47,26,14,24,39,28,18)):
        x=377+i*17
        d.rounded_rectangle((x,378-h//2,x+7,378+h//2), radius=3, fill=accent)
    buf=io.BytesIO()
    buf.name="ananya-now-playing.png"
    canvas.save(buf, format="PNG")
    buf.seek(0)
    return buf

async def generate_now_playing_card(thumbnail_url, title, duration_str):
    try:
        base = await thumbnail(thumbnail_url)
        return await asyncio.to_thread(render, base, title, duration_str)
    except Exception:
        LOGGER.exception("Player artwork failed")
        return None
