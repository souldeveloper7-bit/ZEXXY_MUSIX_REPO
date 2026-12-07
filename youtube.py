import aiohttp
from urllib.parse import quote

# Aapki API ka base URL
API_BASE_URL = "https://jiosavanapiryden.vercel.app/api"

class DownloadError(Exception):
    """Gaana load nahi ho paya."""

async def search_tracks(query: str, limit: int = 8):
    params = {"query": query, "page": 0, "limit": min(15, max(1, limit))}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(f"{API_BASE_URL}/search/songs", params=params) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
        if not data.get("success"):
            return []
        results = []
        for song in (data.get("data") or {}).get("results", []):
            if not song.get("id"):
                continue
            try:
                seconds = max(0, int(song.get("duration") or 0))
            except (ValueError, TypeError):
                seconds = 0
            images = song.get("image") or []
            artists = (song.get("artists") or {}).get("primary") or []
            results.append({
                "id": str(song["id"]), "title": str(song.get("name") or "Unknown"),
                "duration": f"{seconds // 60}:{seconds % 60:02d}",
                "thumbnail": images[-1].get("url", "") if images else "",
                "channel": ", ".join(str(a.get("name") or "") for a in artists),
            })
        return results
    except Exception:
        return []

async def search_track(query: str):
    results = await search_tracks(query, 1)
    return results[0] if results else None

async def get_stream_url(video: str) -> str:
    """
    Aapki API se song ID ke through direct stream URL nikalta hai.
    """
    # Agar video variable mein pehle se ID hai
    song_id = video
    
    url = f"{API_BASE_URL}/songs/{song_id}"
    
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=30) as resp:
                if resp.status != 200:
                    raise DownloadError(f"API Error: {resp.status}")
                
                data = await resp.json()
                
                if not data.get("success") or not data.get("data"):
                    raise DownloadError("API response mein song data nahi mila")
                
                song_info = data["data"][0]
                download_links = song_info.get("downloadUrl", [])
                
                if not download_links:
                    raise DownloadError("API response mein download link nahi mila")
                
                # Sabse best quality (320kbps) aakhri element mein hoti hai
                best_quality_url = download_links[-1].get("url")
                
                if not best_quality_url:
                    raise DownloadError("Download URL nahi mila")
                
                return best_quality_url
                
    except Exception as e:
        raise DownloadError(f"Stream URL fetch error: {e}")

async def get_related_track(title: str, exclude_id: str = None, recent=None):
    excluded = set(recent or [])
    excluded.add(exclude_id)
    for track in await search_tracks(title[:160], 15):
        if track["id"] not in excluded:
            return track
    return None
