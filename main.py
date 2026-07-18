import json
import random
import traceback
import requests

from env import BOT_TOKEN
from gemini import ask_snagster, phrase_result
from snagger import snag_from_message, resend_snag, list_snags, get_stats, get_index_summary, index_exists, resolve_kanger_name, resolve_victim_name
from keyboard import send_snag_grid, handle_callback, build_standalone_actions_keyboard

API = f"https://api.telegram.org/bot{BOT_TOKEN}"


def log(label, obj=None):
    print(f"\n=== {label} ===")
    if obj is not None:
        if isinstance(obj, (dict, list)):
            print(json.dumps(obj, indent=2))
        else:
            print(obj)


def get_updates(offset=None):
    params = {"timeout": 30}
    if offset:
        params["offset"] = offset
    resp = requests.get(f"{API}/getUpdates", params=params)
    data = resp.json()
    if not data.get("ok"):
        log("getUpdates FAILED", data)
        return []
    return data["result"]


def answer_guest_query(guest_query_id, text):
    payload = {
        "guest_query_id": guest_query_id,
        "result": {
            "type": "article",
            "id": "1",
            "title": text[:100] if text else "reply",
            "input_message_content": {"message_text": text},
        },
    }
    log("answerGuestQuery REQUEST", payload)
    resp = requests.post(f"{API}/answerGuestQuery", json=payload)
    data = resp.json()
    log("answerGuestQuery RESPONSE", data)
    return data


def edit_sent_message(sent_info: dict, new_text: str):
    """sent_info = the 'result' object from answerGuestQuery's response.
    Guest replies work like inline query results - editing needs inline_message_id,
    not chat_id/message_id. Only valid while the message is still plain text - once
    it's been converted to media (via resend), use edit_sent_caption instead."""
    if not sent_info:
        return {"ok": False, "error": "no_sent_info"}

    inline_message_id = sent_info.get("inline_message_id")

    if inline_message_id is None:
        log("edit_sent_message: no inline_message_id in sent_info", sent_info)
        return {"ok": False, "error": "missing_inline_message_id"}

    payload = {"inline_message_id": inline_message_id, "text": new_text}
    log("editMessageText REQUEST", payload)
    resp = requests.post(f"{API}/editMessageText", json=payload)
    data = resp.json()
    log("editMessageText RESPONSE", data)
    return data


def edit_sent_caption(inline_message_id: str, new_caption: str, reply_markup: dict = None):
    """Once a message has been converted to media (via editMessageMedia in resend_snag),
    its text has to be changed with editMessageCaption instead of editMessageText."""
    payload = {"inline_message_id": inline_message_id, "caption": new_caption}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    log("editMessageCaption REQUEST", payload)
    resp = requests.post(f"{API}/editMessageCaption", json=payload)
    data = resp.json()
    log("editMessageCaption RESPONSE", data)
    return data


def describe_reply_context(reply_to):
    if reply_to is None:
        return None
    kinds = ["photo", "video", "animation", "sticker", "document", "voice"]
    found = [k for k in kinds if k in reply_to]
    text = reply_to.get("text") or reply_to.get("caption")
    if found:
        desc = f"the replied-to message contains a {found[0]}"
        if text:
            desc += f", with caption: {json.dumps(text)}"
        return desc
    if text:
        # covers both a regular text message AND the bot's own earlier reply, since
        # guest-mode replies land as normal messages once sent - so if the user is
        # replying to something snagster itself said earlier, its exact text shows up
        # here and gemini can actually recall/reference it instead of drawing a blank.
        return f"the replied-to message is plain text: {json.dumps(text)} (can be snagged as a quote)"
    return "the replied-to message has no snaggable media and no text"


PLACEHOLDER_TEXTS = [
    "cooking rn, hold up",
    "gimme a sec, thinking",
    "one sec, brain loading",
    "processing, don't rush a legend",
]

# lightweight in-memory follow-up history per user, so gemini has some recollection
# of the last few things it said even outside of an explicit reply-to. Guest mode
# never sticks around in a chat (one reply per mention, no membership), so this is
# process-local and resets on restart - that's fine, it's just short-term flavor
# memory, not the source of truth (db.json/snagger is still that).
MAX_HISTORY_PER_USER = 5
_user_history: dict = {}


def _remember_turn(user_id: int, user_text: str, bot_text: str):
    history = _user_history.setdefault(user_id, [])
    history.append({"user": user_text, "bot": bot_text})
    del history[:-MAX_HISTORY_PER_USER]


def _describe_history(user_id: int) -> str:
    history = _user_history.get(user_id)
    if not history:
        return None
    lines = [f'user said {json.dumps(h["user"])}, you replied {json.dumps(h["bot"])}' for h in history]
    return "Recent turns with this user (oldest first): " + " | ".join(lines)


def handle_guest_message(guest_msg):
    text = guest_msg.get("text", "")
    reply_to = guest_msg.get("reply_to_message")
    chat_id = guest_msg["chat"]["id"]
    caller_id = guest_msg["from"]["id"]
    guest_query_id = guest_msg["guest_query_id"]

    log("incoming text", text)
    log("reply_to present?", reply_to is not None)

    # fire the placeholder immediately - this is the only guest reply we get,
    # everything after this point edits the resulting message instead.
    placeholder = random.choice(PLACEHOLDER_TEXTS)
    sent = answer_guest_query(guest_query_id, placeholder)
    sent_info = sent.get("result") if sent.get("ok") else None
    inline_message_id = sent_info.get("inline_message_id") if sent_info else None

    def finish(final_text):
        _remember_turn(caller_id, text, final_text)
        if sent_info:
            edit_sent_message(sent_info, final_text)
        else:
            log("no sent_info available, can't edit - placeholder stays as-is")

    context = describe_reply_context(reply_to)
    history_context = _describe_history(caller_id)
    index_summary = get_index_summary()
    log("index summary sent to gemini", index_summary)

    decision = ask_snagster(text, context, index_summary, history_context)
    log("gemini decision", decision)

    action = decision.get("action")
    log("dispatching action", action)

    if action == "reply":
        finish(decision.get("text", "..."))
        return

    if action == "snag":
        if reply_to is None:
            backend_result = {"ok": False, "error": "no_media"}
        else:
            requested_index = decision.get("requested_index")
            backend_result = snag_from_message(reply_to, guest_msg["from"], requested_index)
            if backend_result.get("ok") and backend_result.get("index") is not None:
                backend_result["kanger"] = resolve_kanger_name(backend_result["index"])
                backend_result["victim"] = resolve_victim_name(backend_result["index"])
        log("snag_from_message result", backend_result)
        finish(phrase_result(text, backend_result))
        return

    if action == "resend":
        index = decision.get("index")
        if index is None:
            summary = get_index_summary()
            if summary["count"] == 1:
                index = summary["entries"][0]["index"]
            elif summary["count"] == 0:
                backend_result = {"ok": False, "error": "not_found", "index": None}
                finish(phrase_result(text, backend_result))
                return
            else:
                backend_result = {"ok": False, "error": "ambiguous", "count": summary["count"]}
                finish(phrase_result(text, backend_result))
                return

        # guest mode: we're never a member of the chat, so delivery has to edit the
        # inline message we already own, not sendPhoto/sendVideo/etc to chat_id.
        # Stage 1: attach the media immediately with a fun placeholder caption.
        if inline_message_id:
            backend_result = resend_snag(inline_message_id, index)
        else:
            backend_result = {"ok": False, "error": "no_inline_message"}
        log("resend_snag result", backend_result)

        if backend_result.get("ok"):
            # gemini has no user_id -> name mapping, so python resolves both people
            # here before handing this off: "kanger" ran the snag command, "victim"
            # is who the media was originally posted by / stolen from
            backend_result["kanger"] = resolve_kanger_name(index)
            backend_result["victim"] = resolve_victim_name(index)

        final_text = phrase_result(text, backend_result)

        if backend_result.get("ok"):
            # Stage 2: media is attached - swap in gemini's caption and attach the
            # delete/star row now that processing is actually finished.
            keyboard = build_standalone_actions_keyboard(
                caller_id, backend_result["index"], backend_result.get("starred", False)
            )
            _remember_turn(caller_id, text, final_text)
            edit_sent_caption(inline_message_id, final_text, keyboard)
        else:
            # media was never attached - message is still plain text, edit it normally
            finish(final_text)
        return

    if action == "stats":
        media_type = decision.get("media_type")
        backend_result = get_stats(media_type)
        log("get_stats result", backend_result)
        finish(phrase_result(text, backend_result))
        return

    if action == "list":
        cols = decision.get("grid_cols", 3) or 3
        rows = decision.get("grid_rows", 4) or 4
        backend_result = get_stats()
        intro_text = phrase_result(text, backend_result)
        _remember_turn(caller_id, text, intro_text)
        # guest mode: no chat_id to sendMessage into - the grid has to replace
        # the placeholder inline message itself.
        if inline_message_id:
            grid_result = send_snag_grid(inline_message_id, caller_id, intro_text, cols, rows)
            log("send_snag_grid result", grid_result)
        else:
            log("no inline_message_id available, can't show grid")
        return

    finish(decision.get("text", "not following, say it again"))


def main():
    print("BOT ON")
    offset = None
    while True:
        updates = get_updates(offset)
        if updates:
            log(f"got {len(updates)} update(s)")
        for upd in updates:
            offset = upd["update_id"] + 1
            log("RAW UPDATE", upd)

            guest_msg = upd.get("guest_message")
            callback_query = upd.get("callback_query")

            if guest_msg:
                try:
                    handle_guest_message(guest_msg)
                except Exception:
                    log("EXCEPTION in handle_guest_message", traceback.format_exc())
            elif callback_query:
                try:
                    result = handle_callback(callback_query)
                    log("callback handled", result)
                except Exception:
                    log("EXCEPTION in handle_callback", traceback.format_exc())
            else:
                log("update had no guest_message/callback_query key, ignoring")


if __name__ == "__main__":
    main()
