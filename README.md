# Snagster 📦✨
**A highly professional archival tool for very stupid group chats.**

Snagster is a Telegram bot built for one noble purpose: hoarding digital garbage. It saves memes, videos, stickers, and turns unhinged text messages into aesthetic, inspirational quotes. 

Instead of forcing you to memorize rigid slash commands (`/save`, `/get_meme_3`), Snagster uses Gemini to just... read what you say. It operates entirely in Telegram's **Guest Mode**, meaning it haunts your group chats via inline mentions (`@snagsterbot snag this`) without actually needing an invite or admin permissions.

## ✨ The Features

* **No Slash Commands:** Talk to it like a peer. Reply to a message and say "kang this," "grab it as 15," or "pull up snag 4." It figures out the intent.
* **Digital Kleptomania:** Saves photos, videos, GIFs, documents, voice notes, and stickers. It doesn't download the actual files (saving your hard drive) but hoards Telegram `file_id`s in a local JSON database instead.
* **Dramatic Text Quotes:** If you tell it to snag a plain text message, it fires up a custom PIL pipeline to generate a beautiful, native-looking Telegram quote image complete with profile pictures, gradient backgrounds, and Twemojis.
* **Guest Mode Magic:** It works via inline queries and guest replies. No messy group permissions.
* **The Vault:** Ask it to "show the vault" and it generates a paginated inline keyboard. Tap a button, and the inline message transforms into the saved media.
* **Zero Frameworks:** We rawdog the Telegram API using the `requests` library. No `aiogram` or `python-telegram-bot` bloat here.

## 🛠️ Setup Instructions

You'll need Python 3.x. 

### 1. Install Dependencies
```bash
pip install requests Pillow
```

### 2. The Configuration
Create a file named `env.py` in the root directory. This is where your secrets live.

```python
# env.py
BOT_TOKEN = "1234567890:YOUR_TELEGRAM_BOT_TOKEN"

# You can add multiple keys. It will automatically cycle through them 
# if one gets rate-limited or fails.
GEMINI_API_KEYS = [
    "AIzaSyYourGeminiKeyOne...",
    "AIzaSyYourGeminiKeyTwo..." 
]
```

### 3. The Hardcoded Sacrifices
Because Guest Mode has some weird API limitations, you need to set up a few things in the code:

* **`HARDCODED_OWNER_IDS`**: In `snagger.py` and `keyboard.py`, change `[123456789]` to your actual Telegram User ID. This gives you god-mode permissions to delete anyone's snags.
* **`CACHE_CHAT_ID`**: Create a private Telegram channel, add the bot as an admin, and get the channel's ID (usually starts with `-100`). Put this in `snagger.py` and `keyboard.py`. 
  * *Why?* Telegram doesn't let bots attach entirely new files (like our generated quote PNGs or converted stickers) directly to Guest Mode inline messages. So, Snagster briefly uploads the image to this private channel, steals the resulting `file_id`, attaches *that* to your chat, and deletes the evidence. It's basically media laundering.

### 4. Run it
```bash
python main.py
```

## 🗣️ How to Talk to It

Type `@yourbotname` in any chat, followed by your command. Since it has a chronically-online system prompt, it will talk back.

**To steal something:**
Reply to a message and type:
* `@snagsterbot snag this`
* `@snagsterbot save this as 99` 
* `@snagsterbot kang this quote`

**To retrieve something:**
* `@snagsterbot show me snag 99`
* `@snagsterbot resend it` (if you were just talking about one)
* `@snagsterbot let me see the sticker`

**To view the collection:**
* `@snagsterbot let's see the vault`
* `@snagsterbot show the gallery`

**To check stats:**
* `@snagsterbot how much stuff do we have?`
* `@snagsterbot count of voice notes?`

## 📂 Codebase Geography

If you want to poke around the guts:

* **`main.py`**: The polling loop. Listens for updates and glues the AI decisions to the Telegram API.
* **`gemini.py`**: The brain. Contains the system prompt that forces the bot to act like a 2026 internet gremlin. It uses a two-pass system: Pass 1 decides the action (snag, resend, list), Pass 2 formats the final human-facing reply.
* **`snagger.py`**: The database logic. Reads/writes to `db.json`, tracks who stole what from whom, and triggers the quote generation.
* **`keyboard.py`**: Handles the inline grid, pagination, starring, deleting, and the WebP-to-PNG sticker conversion logic.
* **`quote.py`**: A custom image generation engine built on `Pillow`. It dynamically downloads fonts, calculates text wrapping, fetches profile pictures, and renders emojis because standard PIL is terrible at emojis.
