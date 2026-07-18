import json
import io
import requests
from PIL import Image, UnidentifiedImageError

from env import BOT_TOKEN
from snagger import get_page, get_entry_by_index, star_snag, delete_snag, MEDIA_MAP, HARDCODED_OWNER_IDS

API = f"https://api.telegram.org/bot{BOT_TOKEN}"
CACHE_CHAT_ID = 5037893234  # All sticker previews are uploaded here temporarily

# callback_data format (must stay under 64 bytes): "<kind>:<owner_id>:<page>:<cols>:<rows>:<token>"
# kind is one of:
#   sg - grid navigation / reveal-by-tap. token is an index, or one of the NAV_* constants below.
#   st - toggle star on a revealed snag. token is the index.
#   de - delete a revealed snag. token is the index.
# page/cols/rows are carried on every kind so star/delete can rebuild whatever keyboard
# they're attached to (the grid's pagination row if revealed from a grid, sentinel -1
# values if this is a standalone resend with no grid underneath).
NAV_PREV = "prev"
NAV_NEXT = "next"
NAV_NONE = "none"
STANDALONE = -1  # sentinel page/cols/rows for a resend with no grid keyboard below it


def _encode(kind, owner_id, page, cols, rows, token):
    return f"{kind}:{owner_id}:{page}:{cols}:{rows}:{token}"


def _decode(data: str):
    parts = data.split(":")
    if len(parts) != 6 or parts[0] not in ("sg", "st", "de"):
        return None
    kind, owner_id, page, cols, rows, token = parts
    return {
        "kind": kind,
        "owner_id": int(owner_id),
        "page": int(page),
        "cols": int(cols),
        "rows": int(rows),
        "token": token,
    }


def _target_params(callback_query: dict) -> dict:
    """Guest-mode callbacks (buttons on an inline message we sent via answerGuestQuery)
    carry inline_message_id, not a message object - we're never actually in the chat.
    Falls back to chat_id/message_id for the rare case this bot is used as a normal member."""
    inline_message_id = callback_query.get("inline_message_id")
    if inline_message_id:
        return {"inline_message_id": inline_message_id}
    message = callback_query["message"]
    return {"chat_id": message["chat"]["id"], "message_id": message["message_id"]}


TYPE_EMOJI = {
    "photo": "🖼️",
    "video": "🎬",
    "animation": "🎞️",
    "sticker": "🎭",
    "document": "📄",
    "voice": "🎙️",
}


def _snag_action_row(owner_id, page, cols, rows, index, starred=False):
    star_label = "★ starred" if starred else "⭐ star"
    return [
        {"text": "🗑 delete", "callback_data": _encode("de", owner_id, page, cols, rows, str(index))},
        {"text": star_label, "callback_data": _encode("st", owner_id, page, cols, rows, str(index))},
    ]


def build_keyboard(owner_id: int, page: int, cols: int, rows: int) -> dict:
    page_size = cols * rows
    result = get_page(page, page_size)
    entries = result["entries"]

    rows_out = []
    row = []
    for entry in entries:
        star = "⭐" if entry.get("starred") else ""
        emoji = TYPE_EMOJI.get(entry["type"], "📦")
        label = f"{emoji} #{entry['index']}{star}"
        row.append({
            "text": label,
            "callback_data": _encode("sg", owner_id, result["page"], cols, rows, str(entry["index"])),
        })
        if len(row) == cols:
            rows_out.append(row)
            row = []
    if row:
        rows_out.append(row)

    nav_row = []
    if result["total_pages"] > 1:
        if result["page"] > 0:
            nav_row.append({
                "text": "< prev",
                "callback_data": _encode("sg", owner_id, result["page"], cols, rows, NAV_PREV),
            })
        nav_row.append({
            "text": f"{result['page'] + 1}/{result['total_pages']}",
            "callback_data": _encode("sg", owner_id, result["page"], cols, rows, NAV_NONE),
        })
        if result["page"] < result["total_pages"] - 1:
            nav_row.append({
                "text": "next >",
                "callback_data": _encode("sg", owner_id, result["page"], cols, rows, NAV_NEXT),
            })
    if nav_row:
        rows_out.append(nav_row)

    return {"inline_keyboard": rows_out}, result


def build_standalone_actions_keyboard(owner_id: int, index: int, starred: bool = False) -> dict:
    """Delete+star row for a snag shown via standalone resend, with no grid underneath."""
    return {"inline_keyboard": [_snag_action_row(owner_id, STANDALONE, STANDALONE, STANDALONE, index, starred)]}


def send_snag_grid(inline_message_id: str, owner_id: int, text: str, cols: int = 3, rows: int = 4):
    """Guest mode has no chat_id we can post fresh messages into - the grid has to
    replace the placeholder inline message we already own, via editMessageText."""
    keyboard, _ = build_keyboard(owner_id, 0, cols, rows)
    resp = requests.post(f"{API}/editMessageText", json={
        "inline_message_id": inline_message_id,
        "text": text,
        "reply_markup": keyboard,
    })
    return resp.json()


def answer_callback(callback_query_id: str, text: str = None, alert: bool = False):
    payload = {"callback_query_id": callback_query_id}
    if text:
        payload["text"] = text
        payload["show_alert"] = alert
    resp = requests.post(f"{API}/answerCallbackQuery", json=payload)
    return resp.json()


def _reveal_caption(entry: dict, index: int) -> str:
    emoji = TYPE_EMOJI.get(entry["type"], "📦")
    star_bit = "⭐ starred" if entry.get("starred") else "☆ not starred"
    victim = entry.get("victim_full_name") or entry.get("victim_username") or "unknown"
    kanger = entry.get("kanger_full_name") or entry.get("kanger_username") or "unknown"
    return f"{emoji} snag #{index}\n👤 kanged from {victim} by {kanger}\n{star_bit}"


def _handle_grid(callback_query: dict, decoded: dict) -> dict:
    target = _target_params(callback_query)
    owner_id, page, cols, rows, token = decoded["owner_id"], decoded["page"], decoded["cols"], decoded["rows"], decoded["token"]

    if token == NAV_NONE:
        answer_callback(callback_query["id"])
        return {"ok": True, "reason": "page_indicator_noop"}

    if token in (NAV_PREV, NAV_NEXT):
        new_page = page - 1 if token == NAV_PREV else page + 1
        keyboard, _ = build_keyboard(owner_id, new_page, cols, rows)
        requests.post(f"{API}/editMessageReplyMarkup", json={**target, "reply_markup": keyboard})
        answer_callback(callback_query["id"])
        return {"ok": True, "reason": "page_changed", "new_page": new_page}

    # token is an index - reveal media by editing this message
    index = int(token)
    mid, entry = get_entry_by_index(index)
    if entry is None:
        answer_callback(callback_query["id"], "that one's gone", alert=True)
        return {"ok": False, "reason": "index_missing"}

    _, _, edit_media_type = MEDIA_MAP.get(entry["type"], (None, None, "document"))

    # Explicitly catch voice notes too - they act just like stickers and can't be wrapped as 'document'
    if edit_media_type is None or entry["type"] == "voice":
        answer_callback(callback_query["id"], f"{entry['type']} {index} can't preview inline, use resend", alert=True)
        return {"ok": True, "reason": "unsupported_preview_type"}

    grid_keyboard, _ = build_keyboard(owner_id, page, cols, rows)
    action_row = _snag_action_row(owner_id, page, cols, rows, index, entry.get("starred", False))
    keyboard = {"inline_keyboard": [action_row] + grid_keyboard["inline_keyboard"]}

    # --- Sticker Conversion & Guest Mode Caching ---
    if entry["type"] == "sticker":
        file_info = requests.get(f"{API}/getFile", params={"file_id": entry["file_id"]}).json()
        if not file_info.get("ok"):
            answer_callback(callback_query["id"], "couldn't fetch sticker file from telegram", alert=True)
            return {"ok": False, "reason": "get_file_failed", "telegram_response": file_info}
            
        file_path = file_info["result"]["file_path"]
        file_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
        file_bytes = requests.get(file_url).content
        
        try:
            # Convert WebP to PNG 
            img = Image.open(io.BytesIO(file_bytes))
            img = img.convert("RGBA")
            out_stream = io.BytesIO()
            img.save(out_stream, format="PNG")
            out_bytes = out_stream.getvalue()
        except UnidentifiedImageError:
            # Catches Animated/Video (.tgs / .webm) stickers
            answer_callback(callback_query["id"], f"animated sticker #{index} can't preview inline, use resend", alert=True)
            return {"ok": True, "reason": "unsupported_animated_sticker"}

        if "inline_message_id" in target:
            # 🚨 GUEST MODE RESTRICTION: You cannot upload new files via attach:// when editing an inline_message_id
            # Workaround: Upload the image to CACHE_CHAT_ID, grab the file_id, scrub it instantly, and use the file_id.
            upload_resp = requests.post(f"{API}/sendPhoto", data={
                "chat_id": CACHE_CHAT_ID,
                "disable_notification": True
            }, files={
                "photo": ("sticker.png", out_bytes, "image/png")
            }).json()
            
            if not upload_resp.get("ok"):
                answer_callback(callback_query["id"], "cache upload failed!", alert=True)
                return {"ok": False, "reason": "cache_upload_failed", "telegram_response": upload_resp}
                
            file_id = upload_resp["result"]["photo"][-1]["file_id"]
            
            requests.post(f"{API}/deleteMessage", json={
                "chat_id": CACHE_CHAT_ID,
                "message_id": upload_resp["result"]["message_id"]
            })
            
            resp = requests.post(f"{API}/editMessageMedia", json={
                **target,
                "media": {
                    "type": "photo",
                    "media": file_id,
                    "caption": _reveal_caption(entry, index)
                },
                "reply_markup": keyboard
            })
            result = resp.json()
            
        else:
            # We have a real chat_id (not guest mode), attach:// works perfectly
            media_payload = {
                "type": "photo",
                "media": "attach://converted_sticker.png",
                "caption": _reveal_caption(entry, index)
            }
            resp = requests.post(f"{API}/editMessageMedia", data={
                **target,
                "media": json.dumps(media_payload),
                "reply_markup": json.dumps(keyboard)
            }, files={
                "converted_sticker.png": ("sticker.png", out_bytes, "image/png")
            })
            result = resp.json()
            
    # --- Standard Handling for Everything Else ---
    else:
        resp = requests.post(f"{API}/editMessageMedia", json={
            **target,
            "media": {
                "type": edit_media_type,
                "media": entry["file_id"],
                "caption": _reveal_caption(entry, index),
            },
            "reply_markup": keyboard,
        })
        result = resp.json()

    if not result.get("ok"):
        answer_callback(callback_query["id"], f"telegram wouldn't send {entry['type']} {index}, that file's cooked", alert=True)
        return {"ok": False, "reason": "send_failed", "telegram_response": result}

    answer_callback(callback_query["id"])
    return {"ok": result.get("ok", False), "reason": "media_revealed", "telegram_response": result}


def _handle_star(callback_query: dict, decoded: dict) -> dict:
    target = _target_params(callback_query)
    owner_id, page, cols, rows = decoded["owner_id"], decoded["page"], decoded["cols"], decoded["rows"]
    index = int(decoded["token"])

    entry = star_snag(index)
    if entry is None:
        answer_callback(callback_query["id"], "that one's gone", alert=True)
        return {"ok": False, "reason": "index_missing"}

    starred = entry.get("starred", False)
    action_row = _snag_action_row(owner_id, page, cols, rows, index, starred)

    if page == STANDALONE:
        keyboard = {"inline_keyboard": [action_row]}
    else:
        grid_keyboard, _ = build_keyboard(owner_id, page, cols, rows)
        keyboard = {"inline_keyboard": [action_row] + grid_keyboard["inline_keyboard"]}

    requests.post(f"{API}/editMessageCaption", json={
        **target,
        "caption": _reveal_caption(entry, index),
        "reply_markup": keyboard,
    })
    answer_callback(callback_query["id"], "starred ⭐" if starred else "unstarred")
    return {"ok": True, "reason": "star_toggled", "starred": starred}


def _handle_delete(callback_query: dict, decoded: dict) -> dict:
    target = _target_params(callback_query)
    index = int(decoded["token"])
    caller_id = callback_query["from"]["id"]

    # permission check: only the original snagger or a hardcoded owner id can delete
    mid, entry_before = get_entry_by_index(index)
    if entry_before is None:
        answer_callback(callback_query["id"], "already gone", alert=True)
        return {"ok": False, "reason": "index_missing"}

    if caller_id not in HARDCODED_OWNER_IDS and entry_before.get("kanger_id") != caller_id:
        answer_callback(callback_query["id"], "🚫 not your snag to delete", alert=True)
        return {"ok": False, "reason": "not_allowed"}

    entry = delete_snag(index, requester_id=caller_id)
    if entry is None or (isinstance(entry, dict) and entry.get("error")):
        answer_callback(callback_query["id"], "already gone", alert=True)
        return {"ok": False, "reason": "index_missing"}

    if "message_id" in target:
        # real chat message (bot is an actual member) - can genuinely delete it
        requests.post(f"{API}/deleteMessage", json=target)
        answer_callback(callback_query["id"], "deleted 🗑")
        return {"ok": True, "reason": "message_deleted"}

    # guest/inline message - Telegram gives no way to truly delete these (no chat_id/
    # message_id, only inline_message_id), so the best we can do is scrub it: strip the
    # media attachment back out (editMessageMedia to a tiny placeholder photo won't work
    # without new media, so we fall back to converting the message back to plain text
    # via editMessageCaption - Telegram doesn't allow removing media entirely once
    # attached, but wiping the caption+buttons and leaving a "deleted" caption behind
    # is the closest equivalent). The entry is already removed from the db, so it can't
    # be resent/starred/revealed again either way.

    emoji = TYPE_EMOJI.get(entry["type"], "📦")
    requests.post(f"{API}/editMessageText", json={
        **target,
        "text": f"🗑 {emoji} snag #{index} deleted from the vault",
        "reply_markup": {"inline_keyboard": []},
    })

    answer_callback(callback_query["id"], "deleted from the vault 🗑")
    return {"ok": True, "reason": "inline_message_scrubbed"}


def handle_callback(callback_query: dict) -> dict:
    """Returns a dict describing what happened, for logging."""
    data = callback_query.get("data", "")
    decoded = _decode(data)
    caller_id = callback_query["from"]["id"]

    if decoded is None:
        answer_callback(callback_query["id"], "malformed button, ignoring", alert=True)
        return {"ok": False, "reason": "decode_failed"}

    if caller_id != decoded["owner_id"]:
        answer_callback(callback_query["id"], "not your snags", alert=True)
        return {"ok": False, "reason": "wrong_user"}

    kind = decoded["kind"]
    if kind == "sg":
        return _handle_grid(callback_query, decoded)
    if kind == "st":
        return _handle_star(callback_query, decoded)
    if kind == "de":
        return _handle_delete(callback_query, decoded)

    answer_callback(callback_query["id"], "malformed button, ignoring", alert=True)
    return {"ok": False, "reason": "unknown_kind"}
