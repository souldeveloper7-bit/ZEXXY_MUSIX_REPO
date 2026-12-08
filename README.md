# Ananya Music — Telegram Music Bot

Saari files ek hi folder mein hain — koi subfolder nahi, isliye GitHub app se
ek-ek karke upload karna aasan hai.

## Files
- config.py — env variables
- clients.py — bot, assistant, pytgcalls, mongo setup
- db.py — Mongo mein users/chats track karta hai (broadcast ke liye)
- helpers.py — smallcaps text + random processing text/emoji
- music_queue.py — per-chat queue aur now-playing state
- nowplaying.py — thumbnail se "Now Playing" card image banata hai
- youtube.py — YouTube search + stream URL (ShrutiAPI)
- play.py — saare commands aur buttons (/start, /play, /skip, /pause, /resume, /stop, /id, /broadcast)
- app.py — sab start karta hai (isi ko run karna hai), keep-alive ping bhi isi mein hai
- generate_session.py — assistant ki STRING_SESSION banane ke liye
- requirements.txt, Dockerfile, sample.env

## Setup

1. **Credentials lo**: API_ID/API_HASH (my.telegram.org), BOT_TOKEN (@BotFather),
   MONGO_DB_URI (mongodb.com free cluster), LOG_GROUP_ID aur OWNER_ID (@userinfobot)

2. **STRING_SESSION banao**: `python3 generate_session.py` chalao (alag account use karo)

3. **SUPPORT_URL / CHANNEL_URL**: apne support group aur update channel ka link
   sample.env mein daal do — yeh /start message ke buttons mein use hote hain.

4. **GitHub pe upload**: is folder ki saari files apne repo mein daal do (sab root mein, koi folder nahi banana)

5. **Render pe deploy**: New + > Web Service > Docker > Environment tab mein
   sample.env ke saare variables bharo > Deploy.
   `RENDER_EXTERNAL_URL` khaali chhod do — Render khud set kar deta hai, bot
   isi URL ko har `PING_INTERVAL` seconds mein ping karke sula hone se bachta hai.

6. **Group setup**: Bot aur Assistant dono ko group mein add karo, VC start karo, `/play <song>` try karo

## Commands
- `/play <song>` — gaana bajao ya queue mein daalo (agar pehle se kuch baj raha ho)
- `/skip` — agla gaana
- `/pause` / `/resume`
- `/stop` — VC se nikal jao, queue clear
- `/id` — apni aur group ki ID
- `/reload` (sirf group admin/owner) — check karta hai bot admin hai ya nahi
- `/broadcast <msg>` (sirf OWNER_ID) — sab users ko message bhejo
- `/addvd` (sirf OWNER_ID) — agli image/video/gif jo bhejoge, wahi ab se `/start` message ke saath sabko jayegi
- `/delvd` (sirf OWNER_ID) — `/start` message se set kiya hua media hata deta hai

## Note
`/skip` `/pause` `/resume` `/stop` sirf group admin ya OWNER_ID use kar sakte hain — normal user sirf `/play` use kar sakta hai.

## "Peer id invalid" error fix
Yeh error tab aata tha jab assistant account ke pyrogram session mein us
group ka peer/access_hash cache nahi hota tha (kyunki assistant sirf VC join
karta hai, normal messages nahi padhta). Ab `app.py` startup par ek baar
`assistant.get_dialogs()` chala kar sab groups/channels ka peer cache kar
leta hai, aur agar phir bhi kabhi yeh error aaye to play.py automatically
dialogs refresh karke ek baar retry karta hai.


## Next Gen preview
This branch preserves the existing audio source and owner commands.
- Modern adaptive artwork, reorganized controls, text progress fallback.
- /queue, /shuffle, /remove, /nowplaying, /help.
- /vplay: group administrator replies to a Telegram video they are authorized to share. Max 20 MB, 10 minutes, two concurrent video sessions per process. Start with an empty player.
- Existing music provider is audio-only; video search by name is not included.
- No new paid service. Actual VC tests require the existing Telegram credentials and an active test group. Use only media you have permission to stream.
- Run offline tests: python -m unittest discover -s tests -v


### Studio commands
- /search: eight catalogue results; /play accepts a title.
- /loop: repeat one; /autoplay on/off: persistent opt-in per group, using catalogue results excluding recent IDs (not AI).
- /move, /clearqueue, /sleep: admin-only queue tools and 1–180 minute timer.
- Save button stores up to 100 audio track IDs/titles privately; /favourites and /clearfavourites in DM. No audio files saved.
- Use an authorized catalogue/stream source. This update does not add video search, arbitrary URL downloading or new media providers.
- Tests: python -m compileall -q . && python -m unittest discover -s tests -v. Full Telegram and MongoDB integration tests are still required.

### Runtime recovery
- /status reports bot and assistant readiness; /ping checks bot response.
- Invalid assistant sessions no longer cause endless bot-start retries or repeated group join calls. Generate a fresh session privately and use it on only one running server. Restart after replacing STRING_SESSION.
- Docker builds run compileall and offline tests before the image can deploy. A successful build is not proof of live Telegram playback.

### V3.1 Studio (main)
- /search in groups offers selectable results restricted to the requester, expiring after three minutes.
- /playnext (admin), /replay, /settings, /stats (owner DM), /playfile (admin reply to authorized audio). Local media shares the existing two-slot, 20 MB, 10 minute limit; requires an empty player.
- Refresh catalogue URLs on skip/replay; do not request catalogue URLs for local media.
- Existing features remain. Actual deployment and voice call validation still required.

### V3.2 Video Studio
- Owner DM: upload a video you own or are licensed to stream, reply /addvideo song name. MongoDB stores only Telegram file identifiers and metadata; /delvideo song name removes the registration.
- Group admin: /vplay song name looks up the registered video; /vsearch name shows selectable results. Existing reply-to-file workflow still works. Video and uploaded audio retain 20 MB / 10 minute / two local slots limits. Use an empty player.
- /history shows the last 15 distinct playback starts in process memory; /djmode on/off restricts new audio requests to administrators and persists per group.
- No arbitrary YouTube extraction, unverified provider, external paid API, or copied third-party code. Existing PyTgCalls version retained for compatibility; advanced seek/speed and multiple assistants not included in this release.

### V3.3 DJ Studio
Feature inspiration: [NoxxOP/ShrutixMusic](https://github.com/NoxxOP/ShrutixMusic). Independent implementation; no upstream code copied.
- /auth and /unauth reply to a current group member; /authlist admin only. Authorized DJs may control playback and request audio in DJ mode. Group administrators alone manage permissions.
- /playmode open/dj (or /djmode on/off), /playforce for admins/DJs replaces the current track without clearing queue. /vplayforce admin only, replaces catalogue audio with a registered or replied video; stop existing local media first.
- /player refreshes controls without restarting audio. /activevc and /activev show aggregate local player state in owner DM.
- Seek/speed, multi-assistant and third-party video acquisition remain unimplemented; existing engine and authorized library retained.

### V3.4 Video Discovery
- /vplay and /vplayforce search the owner library first, then Wikimedia Commons music video results marked public domain or CC0 only. /vsearch includes both sources. No API key required. Original-file limit 20 MB, actual duration up to 10 minutes, audio and video tracks required. Source/license link shown on the player. No YouTube retrieval; modern copyrighted songs may be unavailable. Network, FFmpeg and real VC integration still require live validation.


## Personal playlists and rich UI
Use `/addplaylist song one,song two,song three` to save catalogue tracks (100 per message, 1000 per playlist), `/playlist 123` in a group to play them, `/myplaylists` to list, and `/delplaylist 123` to delete. Codes are personal (100–999) and stored in MongoDB. No audio files are duplicated. Existing DJ and queue limits apply. Playlist cards use Bot API rich messages and colored buttons with a legacy fallback; current artwork controls remain unchanged. Playback depends on permitted media availability.

### Rich button theme
All inline controls use Kurigram ButtonStyle enums (blue navigation, green play/save, red stop/close). Text welcome/help/discovery and playlist menus attempt native in-body rich buttons, with compatible inline fallbacks. Photo/video player and its live progress retain styled inline controls so media and callbacks remain compatible.

### Large playlists
`/appendplaylist 123 song four,song five` adds tracks to the same personal code. Maximum 1000 saved songs, 100 names per command subject to Telegram's message length. Atomic MongoDB updates enforce the cap. Playlist playback can queue up to 1000 upcoming metadata-only tracks; normal single-song requests retain their previous 30-track cap. Stream URLs are resolved as tracks play. Long playlist cards show a bounded preview. Existing saved playlists remain compatible.

### Branding
The bot display name and all user-facing menus use Ananya Music. Startup synchronizes the default Telegram profile name; the existing @username, GitHub repository and MongoDB database identifiers stay unchanged to preserve links and saved data.
