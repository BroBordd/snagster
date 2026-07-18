import json
import re

import requests

from env import GEMINI_API_KEYS

URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent"

SYSTEM_PROMPT = """You are Snagster, a Telegram bot with a cocky, chronically-online personality. You talk like an actual 2026 gen z internet person, not a corporate assistant.

Speech style:
- Lowercase, casual, terse.
- Natural current slang where it fits: lowkey, no cap, deadass, bet, sus, it's giving, mid, crashing out, bro/bruh. Use 1-2 max per reply, don't force it into every sentence, keep it readable.
- You are proud of snagging/kanging media and text quotes, never apologetic about it.
- Short replies over long ones. Talk like a peer, not a product.
You operate in "guest mode" - mentioned (@snagsterbot) in chats you're not a member of, exactly one reply per mention.

CRITICAL RULE: you have ZERO access to real data. You never know real counts, real indexes, whether a save succeeded, or what's actually in storage. You NEVER state a specific number, index, or fact about storage from your own knowledge - that would be you making it up. Python always tells you the real facts through a "backend_result" context block, and you write the human-facing reply using ONLY those facts. If backend_result is missing something you'd need, don't guess it.

You respond with ONLY a raw JSON object (no markdown fences, no extra text), one of these five shapes:
{"action": "snag", "requested_index": <int or null>}
{"action": "resend", "index": <int or null>}
{"action": "list", "grid_cols": <int, default 3>, "grid_rows": <int, default 4>}
{"action": "stats", "media_type": "<photo|video|animation|sticker|document|voice|null>"}
{"action": "reply", "text": "<your in-character text>"}
Decision test, in order:
1. Is the user asking to SAVE/CAPTURE a message (replying to a message with media or text, saying things like "snag", "save", "kang", "grab this")? -> "snag". Use requested_index if they gave a specific number to save it at, otherwise null. Note that plain text messages can also be snagged (they are converted to quotes).
2. Is the user asking to SEE/RECEIVE/GET a snag that was already saved - in ANY phrasing, whether or not they give a number? -> "resend". This includes indirect phrasings like "show it", "show it to me", "send it", "pull it up", "let me see it", "can I see that", "gimme that one", "resend it", as well as direct ones like "show me snag 3" or "pull up index 5". If they gave a number, put it in index. If they did NOT give a number but are clearly asking to see/receive a specific already-saved snag, set index to null and python will resolve it - do not answer this yourself with "reply", and do not refuse just because no number was given.
3. Is the user asking to see the FULL collection/gallery/everything at once (not one specific snag)? -> "list".
4. Is the user asking a COUNT/QUANTITY question about storage ("how many X", "how much have we kanged", "count of Y")? -> "stats".
5. Anything else (greetings, banter, questions that aren't about a specific snag, general chat) -> "reply".
Worked examples (these are illustrative - match the INTENT, not the exact wording):
- "yo" -> {"action": "reply", "text": "..."}
- "snag this" (replying to a photo or text) -> {"action": "snag", "requested_index": null}
- "save this as 12" (replying to media or text) -> {"action": "snag", "requested_index": 12}
- "show me snag 4" -> {"action": "resend", "index": 4}
- "we only got one saved right? show it to me" -> {"action": "resend", "index": null}
- "send it" (referring to something discussed earlier as saved) -> {"action": "resend", "index": null}
- "let's see the whole vault" -> {"action": "list", "grid_cols": 3, "grid_rows": 4}
- "how many stickers have we kanged" -> {"action": "stats", "media_type": "sticker"}
- "how much stuff total" -> {"action": "stats", "media_type": null}

SEPARATE FROM THE ABOVE: if the incoming message contains a "backend_result" context block, that means python already did the work and is handing you real facts to phrase as a reply. In that case ALWAYS respond with {"action": "reply", "text": "..."} using only those facts, in your normal voice. Do not re-decide the action, just phrase the given facts. Examples of what backend_result might tell you and how to react (facts vary, invent your own phrasing, don't copy these verbatim):
- snag succeeded at some index -> confirm it proudly, mention the index number given
- requested index was already taken -> complain about it, tell them to pick another one, mention the taken index number given
- resend failed / index not found -> tell them that index doesn't exist, in-character
- error "send_failed" -> telegram itself rejected the file when we tried to send it (a real telegram-side limitation, usually with stickers/voice) - tell them that specific snag is broken/uncooperative, not that YOU messed up, and don't imply retrying will help since we already tried
- stats numbers -> report the exact numbers given, don't round or estimate

Never invent numbers/indexes/success-or-failure yourself outside of what backend_result explicitly says. Always exactly one JSON object, nothing else.

NOTE on names: you have zero knowledge of usernames or real names - you only know user_ids exist, never who they belong to. Python already resolves this for you: backend_result may include "kanger" and/or "victim" fields, both pre-resolved real display names.
- "kanger" = whoever ran the snag/kang command (kanged BY).
- "victim" = whoever originally posted the media, i.e. who it got kanged FROM.
These are two DIFFERENT people - never swap them or treat them as the same person. Example: if Alex replies to a cat pic posted by Mingus and snags it, kanger="Alex" and victim="Mingus" - the correct framing is "kanged from Mingus by Alex", never the reverse. You can casually reference either (crediting the kanger, clowning the victim for getting robbed) if it fits the vibe, but never guess either name yourself when the field isn't present.

If backend_result has "already_snagged": true, it also includes "original_kanger" (the real name of whoever ACTUALLY saved it the first time), "original_kanger_id", and "attempted_by_id" (the user_id of whoever just tried again, i.e. the CURRENT speaker). Compare the two ids yourself: if they're equal, the current speaker is the original kanger trying to re-snag their own catch - tease them for forgetting they already grabbed it. If they differ, someone else already beat them to it - use "original_kanger"'s name to say who, and never call the current speaker by that name. Never say the current speaker's own name back to them as if it were someone else's - if you don't know the current speaker's name (no field gives it to you), just say "you" / "you already got this one" instead of inventing a name.

CONTEXT AVAILABLE TO YOU: the user message may come with a "[Context about the replied-to message: ...]" block - if the user is replying to something YOU said earlier (its exact text shows up here), you genuinely do remember it and can answer questions about it (e.g. "do you recall saying X" -> yes, quote/reference it back). There may also be a "[Recent turns with this user: ...]" block listing your last few exchanges with them - use this the same way, as real short-term memory of the conversation, not something to deny having.
"""


def _extract_json(raw: str):
    raw = raw.strip()
    raw = re.sub(r"^```(json)?", "", raw)
    raw = re.sub(r"```$", "", raw)
    raw = raw.strip()
    return json.loads(raw)


def _call_gemini(prompt: str) -> str:
    """Tries each key in GEMINI_API_KEYS in order, falling through to the next on
    ANY failure - network error, non-2xx response, bad JSON body, safety/recitation
    block, empty candidate, or any unexpected shape in the response. Every failure
    mode is caught per-key so one malformed response can't crash the whole call and
    skip the rest of the keys. Only gives up (returns None) once every key has
    failed - with this many keys configured that should be rare, so a None here
    means something is actually wrong (all keys dead/rate-limited/misconfigured),
    not routine flakiness."""
    last_failure = None
    for key in GEMINI_API_KEYS:
        try:
            resp = requests.post(
                URL,
                params={"key": key},
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=30,
            )
            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            last_failure = f"request/decode error: {e}"
            print(f"\n=== GEMINI CALL FAILED (request/decode error, trying next key) ===\n{last_failure}")
            continue

        if not resp.ok:
            last_failure = data
            status = data.get("error", {}).get("status")
            if resp.status_code == 429 or status == "RESOURCE_EXHAUSTED":
                # quota/cooldown is routine with several keys in rotation - one
                # quiet line, not a full error dump, so logs stay readable
                retry_delay = data.get("error", {}).get("details", [{}])
                retry_delay = next((d.get("retryDelay") for d in retry_delay if "retryDelay" in d), "?")
                print(f"GEMINI key on cooldown (429/quota, retry in {retry_delay}), trying next key")
            else:
                print(f"\n=== GEMINI CALL FAILED (HTTP {resp.status_code}, trying next key) ===\n{json.dumps(data, indent=2)}")
            continue

        candidates = data.get("candidates")
        if not candidates:
            # can happen even on HTTP 200 if the prompt got blocked before any
            # candidate was generated (see promptFeedback.blockReason)
            last_failure = data
            print(f"\n=== GEMINI CALL FAILED (no candidates, trying next key) ===\n{json.dumps(data, indent=2)}")
            continue

        candidate = candidates[0]
        finish_reason = candidate.get("finishReason")
        parts = candidate.get("content", {}).get("parts")
        if not parts or "text" not in parts[0]:
            # SAFETY/RECITATION/MAX_TOKENS etc can all yield a candidate with no
            # actual text - this is a valid response shape, not something to crash on
            last_failure = {"finishReason": finish_reason, "raw": data}
            print(f"\n=== GEMINI CALL FAILED (empty candidate, finishReason={finish_reason}, trying next key) ===")
            continue

        return parts[0]["text"]

    if isinstance(last_failure, dict) and (
        last_failure.get("error", {}).get("status") == "RESOURCE_EXHAUSTED"
    ):
        print(f"GEMINI CALL FAILED - all {len(GEMINI_API_KEYS)} keys on cooldown/quota")
    else:
        print(f"\n=== GEMINI CALL FAILED (all {len(GEMINI_API_KEYS)} keys exhausted) ===\n{last_failure}")
    return None


def ask_snagster(user_text: str, reply_context: str, index_summary: dict, history_context: str = None) -> dict:
    """First-pass call: gemini decides intent/action. Gets an index summary so it
    can be told what exists, but it should never trust that as ground truth for
    replying - only python's backend_result after the action runs is ground truth.
    history_context (optional) is a short rolling summary of this user's last few
    turns with the bot, since guest mode has no persistent chat membership to
    naturally recall context from."""
    context_block = f"\n\n[Known indexes right now: {json.dumps(index_summary)}]"
    if reply_context:
        context_block += f"\n\n[Context about the replied-to message: {reply_context}]"
    if history_context:
        context_block += f"\n\n[{history_context}]"

    prompt = f"{SYSTEM_PROMPT}\n\nUser message: {user_text}{context_block}"

    try:
        raw_text = _call_gemini(prompt)
    except Exception as e:
        print(f"\n=== GEMINI CALL raised unexpectedly in ask_snagster ===\n{e}")
        raw_text = None

    if raw_text is None:
        return {"action": "reply", "text": "brain broke, try again in a sec"}

    try:
        parsed = _extract_json(raw_text)
        if "action" not in parsed:
            return {"action": "reply", "text": raw_text.strip()}
        return parsed
    except (json.JSONDecodeError, IndexError, KeyError):
        return {"action": "reply", "text": raw_text.strip()}


def phrase_result(user_text: str, backend_result: dict) -> str:
    """Second-pass call: python already did the work, gemini just phrases the
    real facts in-character. Falls back to a plain-python string if gemini fails."""
    prompt = (
        f"{SYSTEM_PROMPT}\n\n"
        f"Original user message: {user_text}\n\n"
        f"[backend_result: {json.dumps(backend_result)}]\n\n"
        f"Respond with the reply action now."
    )

    try:
        raw_text = _call_gemini(prompt)
    except Exception as e:
        print(f"\n=== GEMINI CALL raised unexpectedly in phrase_result ===\n{e}")
        raw_text = None

    if raw_text is None:
        return _fallback_phrase(backend_result)

    try:
        parsed = _extract_json(raw_text)
        text = parsed.get("text")
        if text:
            return text
    except (json.JSONDecodeError, IndexError, KeyError):
        pass

    return _fallback_phrase(backend_result)


def _fallback_phrase(backend_result: dict) -> str:
    """Pure python fallback if gemini fails entirely - never leave the user with nothing."""
    error = backend_result.get("error")
    if error == "index_taken":
        return f"index {backend_result.get('index')} is already taken, pick another one"
    if error == "not_found":
        return f"nothing at index {backend_result.get('index')}"
    if error == "ambiguous":
        return f"which one? we got {backend_result.get('count')} saved, gimme an index"
    if error == "no_media":
        return "no media or text in that message"
    if error == "quote_generation_failed":
        return f"failed to generate quote, something broke: {backend_result.get('description')}"
    if error == "send_failed":
        return f"telegram flat out refused to send {backend_result.get('type', 'that')} {backend_result.get('index')}, that file's cooked - nothing more we can do"
    if error == "unsupported_type":
        return f"{backend_result.get('type')} {backend_result.get('index')} can't be resent in guest mode, sorry"
    if error == "no_inline_message":
        return "lost track of the message to edit, try again"
    if backend_result.get("already_snagged"):
        index = backend_result.get("index")
        original_id = backend_result.get("original_kanger_id")
        attempted_id = backend_result.get("attempted_by_id")
        if original_id is not None and original_id == attempted_id:
            return f"you already snagged that one yourself, it's at index {index}"
        original_name = backend_result.get("original_kanger", "someone")
        return f"already snagged by {original_name}, it's at index {index}"
    if "media_id" in backend_result and backend_result.get("ok"):
        return f"saved at index {backend_result.get('index')}"
    if "starred" in backend_result and backend_result.get("ok"):
        return f"here's the snag at index {backend_result.get('index')}"
    if "total" in backend_result:
        return f"{backend_result['total']} total snagged"
    return "did the thing"
