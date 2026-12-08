"""Search Wikimedia Commons for reusable public-domain/CC0 music videos only."""
import asyncio
import json
import math
import re
from urllib.parse import urlsplit
import aiohttp
from video_library import MAX_BYTES, MAX_SECONDS

API = "https://commons.wikimedia.org/w/api.php"
HEADERS = {"User-Agent": "AnanyaMusicVideo/3.7 (https://github.com/souldeveloper7-bit/ZEXXY_MUSIX_REPO)"}
LICENSES = {"public domain", "cc0", "cc0 1.0"}
MIMES = {"video/webm", "video/ogg", "application/ogg", "video/mp4"}
_slots = asyncio.Semaphore(3)

class MediaError(Exception):
    pass

def trusted(url, host):
    try:
        u = urlsplit(url)
        return u.scheme == "https" and u.hostname == host and u.port in (None, 443) and not u.username and not u.password
    except (ValueError, TypeError, AttributeError):
        return False

def parse_page(page):
    try:
        info = page["imageinfo"][0]
        meta = info.get("extmetadata", {})
        license_name = str(meta.get("LicenseShortName", {}).get("value", "")).strip()
        if license_name.casefold() not in LICENSES:
            return None
        if meta.get("Restrictions", {}).get("value") or str(meta.get("Copyrighted", {}).get("value", "")).casefold() == "true":
            return None
        if info.get("mime") not in MIMES or info.get("mediatype") not in ("VIDEO", "MULTIMEDIA"):
            return None
        size = int(info["size"])
        duration = float(info.get("duration") or 0)
        if not 0 < size <= MAX_BYTES or not math.isfinite(duration) or duration < 0 or duration > MAX_SECONDS:
            return None
        url, source = info["url"], info["descriptionurl"]
        if not trusted(url, "upload.wikimedia.org") or not trusted(source, "commons.wikimedia.org"):
            return None
        pid = int(page["pageid"])
        title = str(page["title"]).removeprefix("File:").rsplit(".", 1)[0].replace("_", " ")[:100]
        return {"_id": "commons:"+str(pid), "unique_id": "commons:"+str(pid), "pageid": pid,
                "title": title, "source": "commons", "url": url, "source_page": source,
                "size": size, "duration": int(duration), "license": license_name}
    except (KeyError, IndexError, ValueError, TypeError, AttributeError, OverflowError):
        return None

async def _query(params):
    args = {"action":"query", "format":"json", "formatversion":2, "prop":"imageinfo",
            "iiprop":"url|size|mime|mediatype|extmetadata", "iiextmetadatafilter":"LicenseShortName|Copyrighted|Restrictions", **params}
    async with _slots:
        async with aiohttp.ClientSession(headers=HEADERS, timeout=aiohttp.ClientTimeout(total=12)) as session:
            async with session.get(API, params=args, allow_redirects=False) as res:
                if res.status != 200:
                    raise MediaError("Online video catalogue unavailable.")
                data = await res.json()
    if "error" in data:
        raise MediaError("Online video catalogue unavailable.")
    pages = data.get("query", {}).get("pages", [])
    return [entry for p in sorted(pages, key=lambda p:p.get("index",0)) if (entry:=parse_page(p))]

async def search(query, limit=8):
    # Plain words only, with a music-video filter. No arbitrary remote URLs.
    words = " ".join(re.findall(r"[^\W_]+", str(query)[:100], re.UNICODE))
    if not words:
        return []
    return (await _query({"generator":"search", "gsrsearch":words+" music filetype:video", "gsrnamespace":6, "gsrlimit":20}))[:max(0,min(8,limit))]

async def refresh(pageid):
    results = await _query({"pageids":int(pageid)})
    return results[0] if results else None

async def download(entry, path):
    # Recheck metadata before fetching; do not follow redirects or accept arbitrary URLs.
    current = await refresh(entry["pageid"])
    if not current:
        raise MediaError("The video is no longer eligible for streaming.")
    async with aiohttp.ClientSession(headers=HEADERS, timeout=aiohttp.ClientTimeout(total=60)) as session:
        async with session.get(current["url"], allow_redirects=False) as res:
            if res.status != 200 or (res.content_length is not None and res.content_length > MAX_BYTES):
                raise MediaError("Video could not be downloaded within the media limit.")
            size = 0
            with open(path, "wb") as f:
                async for chunk in res.content.iter_chunked(65536):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise MediaError("Video exceeds 20 MB.")
                    f.write(chunk)
            if not size:
                raise MediaError("Empty video.")

async def probe(path):
    proc = await asyncio.create_subprocess_exec("ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
        "-show_entries", "format=duration:stream=codec_type", "-of", "json", path,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=12)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise MediaError("Media validation timed out.")
    try:
        data = json.loads(out)
        kinds = {s["codec_type"] for s in data["streams"]}
        seconds = float(data["format"]["duration"])
        if proc.returncode or not {"audio","video"} <= kinds or not math.isfinite(seconds) or not 0 < seconds <= MAX_SECONDS:
            raise ValueError
        return max(1, int(seconds))
    except (KeyError, ValueError, TypeError):
        raise MediaError("This file must contain audio and video and be at most 10 minutes.")
