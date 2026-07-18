import json
import os
import random
import time

import requests

from env import BOT_TOKEN
from quote import PythonQuoteAPI

API = f"https://api.telegram.org/bot{BOT_TOKEN}"
DB_PATH = os.path.join(os.path.dirname(__file__), "db.json")

# your user id(s) - always allowed to delete any snag regardless of who saved it.
HARDCODED_OWNER_IDS = [123456789]
CACHE_CHAT_ID = 5037893234

quote_api = PythonQuoteAPI()

FUN_REVEAL_CAPTIONS = [
    "🔓 vault's open, hang tight",
    "📦 unpacking the goods...",
    "🎯 found it, prettying it up",
    "✨ snag secured, one sec",
    "🗃️ pulling this one from the archive",
    "🛠️ dusting off the pixels",
]

# maps media type -> (send method, field name, input_media type for editMessageMedia)
# send method / field name are unused now that guest mode never sendX's to a chat_id,
# kept here since edit_media_type is still needed to know what editMessageMedia accepts.
# editMessageMedia's InputMedia only ever accepts animation/document/audio/photo/video -
# there's no InputMediaSticker at all, so stickers/voice go through as a raw "document"
# attachment using the same file_id. This can still get rejected by Telegram itself
# (MEDIA_NEW_INVALID) since a sticker's file_id is tagged sticker-class server-side -
# that's a genuine Telegram-side limitation, not something client-side retries fix.
MEDIA_MAP = {
    "photo": ("sendPhoto", "photo", "photo"),
    "video": ("sendVideo", "video", "video"),
    "animation": ("sendAnimation", "animation", "animation"),
    "sticker": ("sendSticker", "sticker", "document"),
    "document": ("sendDocument", "document", "document"),
    "voice": ("sendVoice", "voice", "document"),
}


def _load_db() -> dict:
    if not os.path.exists(DB_PATH):
        return {}
    with open(DB_PATH, "r") as f:
        return json.load(f)


def _save_db(db: dict):
    with open(DB_PATH, "w") as f:
        json.dump(db, f, indent=2)


def _next_index(db: dict) -> int:
    if not db:
        return 1
    return max(entry.get("index", 0) for entry in db.values()) + 1


def _full_name(user: dict) -> str:
    first = user.get("first_name", "")
    last = user.get("last_name", "")
    name = f"{first} {last}".strip()
    return name or user.get("username") or "unknown"


def _get_media_from_message(message: dict):
    """Returns (media_type, file_id, file_unique_id) or None if no snaggable media.
    We never download the file - file_id is a permanent Telegram reference, so
    there's nothing to store locally."""
    if "photo" in message:
        largest = message["photo"][-1]
        return "photo", largest["file_id"], largest["file_unique_id"]
    if "video" in message:
        v = message["video"]
        return "video", v["file_id"], v["file_unique_id"]
    if "animation" in message:
        a = message["animation"]
        return "animation", a["file_id"], a["file_unique_id"]
    if "sticker" in message:
        s = message["sticker"]
        return "sticker", s["file_id"], s["file_unique_id"]
    if "document" in message:
        d = message["document"]
        return "document", d["file_id"], d["file_unique_id"]
    if "voice" in message:
        v = message["voice"]
        return "voice", v["file_id"], v["file_unique_id"]
    return None


def _get_user_photo_url(user_id: int):
    try:
        resp = requests.post(f"{API}/getUserProfilePhotos", json={"user_id": user_id, "limit": 1}).json()
        if not resp.get("ok") or not resp["result"]["photos"]:
            return None
        file_id = resp["result"]["photos"][0][-1]["file_id"]
        f_resp = requests.post(f"{API}/getFile", json={"file_id": file_id}).json()
        if not f_resp.get("ok"):
            return None
        file_path = f_resp["result"]["file_path"]
        return f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
    except Exception:
        return None


def resolve_kanger_name(index: int) -> str:
    """python's user_id -> display name lookup for the KANGER (the person who ran
    the snag command), NOT the original poster of the media. gemini doesn't know
    usernames/full names, so when it needs to credit/clown whoever's responsible
    for kanging a snag it hands python the index and python fills in the real
    kanger's name here before building backend_result."""
    _, entry = get_entry_by_index(index)
    if entry is None:
        return "unknown"
    return entry.get("kanger_full_name") or entry.get("kanger_username") or "unknown"


def resolve_victim_name(index: int) -> str:
    """python's user_id -> display name lookup for the VICTIM (whoever originally
    posted the media that got kanged from them)."""
    _, entry = get_entry_by_index(index)
    if entry is None:
        return "unknown"
    return entry.get("victim_full_name") or entry.get("victim_username") or "unknown"


def kang_line(index: int) -> str:
    """e.g. 'kanged from Mingus by Alex'. Victim first (who it was stolen from),
    kanger second (who actually ran the bot)."""
    _, entry = get_entry_by_index(index)
    if entry is None:
        return "kanged from unknown by unknown"
    victim = entry.get("victim_full_name") or entry.get("victim_username") or "unknown"
    kanger = entry.get("kanger_full_name") or entry.get("kanger_username") or "unknown"
    return f"kanged from {victim} by {kanger}"


def get_index_summary() -> dict:
    """Lightweight summary for gemini's context: which indexes exist and their types.
    Never includes file_ids - just enough for gemini to check existence."""
    db = _load_db()
    entries = []
    for mid, info in db.items():
        entries.append({"index": info.get("index"), "type": info.get("type")})
    entries.sort(key=lambda e: e["index"] or 0)
    return {"count": len(entries), "entries": entries}


def index_exists(index: int) -> bool:
    db = _load_db()
    return any(entry.get("index") == index for entry in db.values())


def snag_from_message(message: dict, kanger: dict, requested_index: int = None) -> dict:
    """message = the replied-to message dict (the VICTIM's message - whoever
    originally posted the media, i.e. who it was kanged FROM). kanger = the
    "from" dict of the person who actually ran the snag command (who it was
    kanged BY) - these are two different people and must never be confused.
    Records the media's file_id in db - no download, Telegram is the storage.
    If requested_index is given, validates it's free before using it - caller
    must have already checked via index_exists() but this re-checks to be safe."""
    media = _get_media_from_message(message)
    if media is None:
        text = message.get("text") or message.get("caption")
        if text:
            victim_user = message.get("from", {})
            photo_url = _get_user_photo_url(victim_user.get("id"))
            msg_data = {
                "from": {
                    "id": victim_user.get("id", 1),
                    "name": _full_name(victim_user),
                },
                "text": text
            }
            if photo_url:
                msg_data["from"]["photo"] = {"url": photo_url}
            
            reply_to = message.get("reply_to_message")
            if reply_to:
                r_user = reply_to.get("from", {})
                r_text = reply_to.get("text") or reply_to.get("caption") or "Media"
                msg_data["replyMessage"] = {
                    "from": {
                        "id": r_user.get("id", 1),
                        "name": _full_name(r_user)
                    },
                    "text": r_text
                }
            
            payload = {
                "type": "quote",
                "format": "png",
                "backgroundColor": "random",
                "messages": [msg_data],
                "ext": True
            }
            
            try:
                img_bytes = quote_api.generate(payload)
                upload_resp = requests.post(f"{API}/sendPhoto", data={
                    "chat_id": CACHE_CHAT_ID,
                    "disable_notification": True
                }, files={
                    "photo": ("quote.png", img_bytes, "image/png")
                }).json()
                
                if not upload_resp.get("ok"):
                    return {"ok": False, "error": "send_failed", "description": upload_resp.get("description", "Failed to upload quote to cache")}
                
                largest_photo = upload_resp["result"]["photo"][-1]
                media = ("photo", largest_photo["file_id"], largest_photo["file_unique_id"])
                
                # attempt cleanup of cache message
                requests.post(f"{API}/deleteMessage", json={
                    "chat_id": CACHE_CHAT_ID,
                    "message_id": upload_resp["result"]["message_id"]
                })
            except Exception as e:
                return {"ok": False, "error": "quote_generation_failed", "description": str(e)}
        else:
            return {"ok": False, "error": "no_media"}

    media_type, file_id, file_unique_id = media

    db = _load_db()

    if file_unique_id in db:
        existing = db[file_unique_id]
        return {
            "ok": True,
            "already_snagged": True,
            "media_id": file_unique_id,
            "type": media_type,
            "index": existing.get("index"),
            # who ORIGINALLY kanged it - could be the same person trying again, or
            # someone else entirely. Always attach the real name, never let gemini guess.
            "original_kanger": existing.get("kanger_full_name") or existing.get("kanger_username") or "unknown",
            "original_kanger_id": existing.get("kanger_id"),
            "attempted_by_id": kanger.get("id"),
        }

    if requested_index is not None:
        if index_exists(requested_index):
            return {"ok": False, "error": "index_taken", "index": requested_index}
        use_index = requested_index
    else:
        use_index = _next_index(db)

    victim = message.get("from", {})
    db[file_unique_id] = {
        "index": use_index,
        "type": media_type,
        "file_id": file_id,
        "starred": False,
        # kanged BY - whoever ran the bot/command
        "kanger_id": kanger.get("id"),
        "kanger_username": kanger.get("username", "unknown"),
        "kanger_full_name": _full_name(kanger),
        # kanged FROM - the victim, original poster of the media
        "victim_id": victim.get("id"),
        "victim_username": victim.get("username", "unknown"),
        "victim_full_name": _full_name(victim),
        "message_date": message.get("date"),
        "snagged_at": int(time.time()),
    }
    _save_db(db)

    return {"ok": True, "already_snagged": False, "media_id": file_unique_id, "type": media_type, "index": use_index}


def get_entry_by_index(index: int):
    db = _load_db()
    for mid, entry in db.items():
        if entry.get("index") == index:
            return mid, entry
    return None, None


def resend_snag(inline_message_id: str, index: int) -> dict:
    """Guest-mode delivery: we're never a member of the chat, so this can only ever
    edit the inline message we already own via answerGuestQuery - never sendX to
    chat_id. Attaches the media with a fun placeholder caption immediately; the caller
    is expected to follow up with a nicer caption (and the star/delete buttons) once
    it has one, via a separate editMessageCaption call.
    Every type sends via its real editMessageMedia type except stickers/voice, which
    have no InputMedia equivalent at all - those go through as a raw "document" using
    the same file_id (see MEDIA_MAP). Telegram can still reject that outright with
    MEDIA_NEW_INVALID for some stickers (their file_id is tagged sticker-class on
    Telegram's end) - that's a genuine server-side limitation, not something we can
    paper over with client-side retries, so a failure here is reported honestly as
    "send_failed" rather than silently doing nothing."""
    mid, entry = get_entry_by_index(index)
    if entry is None:
        return {"ok": False, "error": "not_found", "index": index}

    _, _, edit_media_type = MEDIA_MAP.get(entry["type"], (None, None, "document"))

    if edit_media_type is None:
        # defensive fallback only - every known type maps to a real editMessageMedia
        # type (falling back to "document" for stickers/voice), so this shouldn't hit
        return {"ok": False, "error": "unsupported_type", "index": index, "type": entry["type"]}

    if not inline_message_id:
        return {"ok": False, "error": "no_inline_message"}

    resp = requests.post(f"{API}/editMessageMedia", json={
        "inline_message_id": inline_message_id,
        "media": {
            "type": edit_media_type,
            "media": entry["file_id"],
            "caption": random.choice(FUN_REVEAL_CAPTIONS),
        },
    })
    result = resp.json()
    if not result.get("ok"):
        return {
            "ok": False,
            "error": "send_failed",
            "index": index,
            "type": entry["type"],
            "description": result.get("description"),
        }
    return {"ok": True, "index": index, "type": entry["type"], "starred": entry.get("starred", False)}


def star_snag(index: int):
    """Toggles the starred flag for a snag. Returns the updated entry, or None if
    the index doesn't exist."""
    db = _load_db()
    for mid, entry in db.items():
        if entry.get("index") == index:
            entry["starred"] = not entry.get("starred", False)
            _save_db(db)
            return entry
    return None


def can_delete(index: int, requester_id: int) -> bool:
    """Only the person who snagged it, or a hardcoded owner id, may delete it."""
    if requester_id in HARDCODED_OWNER_IDS:
        return True
    _, entry = get_entry_by_index(index)
    if entry is None:
        return False
    return entry.get("kanger_id") == requester_id


def delete_snag(index: int, requester_id: int = None):
    """Removes a snag from the database entirely. Returns the removed entry, or
    None if the index didn't exist. If requester_id is given, the deletion is only
    performed when the requester is allowed to (the original snagger, or a hardcoded
    owner id) - otherwise returns {"ok": False, "error": "not_allowed"}. Does not
    touch Telegram messages - the caller is responsible for cleaning up whatever's
    on screen."""
    if requester_id is not None and not can_delete(index, requester_id):
        return {"ok": False, "error": "not_allowed"}
    db = _load_db()
    for mid, entry in list(db.items()):
        if entry.get("index") == index:
            removed = db.pop(mid)
            _save_db(db)
            return removed
    return None


def list_snags() -> dict:
    db = _load_db()
    return {"ok": True, "snags": db}


def get_stats(media_type: str = None) -> dict:
    """Computes storage stats in pure python - counts, total, per-type breakdown.
    If media_type is given, also returns the filtered count for that type."""
    db = _load_db()

    by_type = {}
    for entry in db.values():
        t = entry.get("type", "unknown")
        by_type[t] = by_type.get(t, 0) + 1

    result = {
        "ok": True,
        "total": len(db),
        "by_type": by_type,
    }

    if media_type:
        result["filtered_type"] = media_type
        result["filtered_count"] = by_type.get(media_type, 0)

    return result


def get_page(page: int, page_size: int) -> dict:
    """Returns the slice of snags (sorted by index) for a given page, plus total page count."""
    db = _load_db()
    entries = sorted(db.values(), key=lambda e: e.get("index", 0))
    total_pages = max(1, (len(entries) + page_size - 1) // page_size)
    page = max(0, min(page, total_pages - 1))
    start = page * page_size
    chunk = entries[start:start + page_size]
    return {"entries": chunk, "page": page, "total_pages": total_pages, "total": len(entries)}
