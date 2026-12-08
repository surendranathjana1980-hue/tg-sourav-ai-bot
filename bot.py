"""
Telegram AI Bot — Webhook version for Render Free Web Service
- Telegram sends updates to /webhook, bot replies immediately, no polling loop
- /health endpoint for UptimeRobot to ping every 5 min (keeps free service awake)
- Same AI backend: Gemini gemini-flash-lite-latest, fast-paths for Hi/Yes/No/Thanks/story ideas

Run locally:
  TELEGRAM_BOT_TOKEN=... GEMINI_API_KEY=... python3 bot_webhook.py
  Then set Telegram webhook to https://<your-render-url>/webhook
  (Render sets WEBHOOK_URL automatically if you set it as env var)

Env vars on Render:
  TELEGRAM_BOT_TOKEN, GEMINI_API_KEY, WEBHOOK_URL (e.g. https://tg-sourav-ai-bot.onrender.com)
"""
import os
import asyncio
import aiohttp
from aiohttp import web

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
WEBHOOK_URL = os.environ.get("WEBHOOK_URL", "")
PORT = int(os.environ.get("PORT", "10000"))

SYSTEM_PROMPT = (
    "You are a friendly, helpful AI assistant on Telegram. "
    "Reply in the same language and script the user writes in — "
    "Bengali, Hindi, Hinglish or English. Keep answers natural, short and helpful."
)
histories = {}
MAX_HISTORY = 12
PROXY = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or os.environ.get("http_proxy")


def api_url(method: str) -> str:
    return f"https://api.telegram.org/bot{TOKEN}/{method}"


async def tg_post(session, method: str, payload: dict):
    # Render-এ কোনো proxy নেই, তাই proxy=None হলে সরাসরি যাবে
    async with session.post(api_url(method), json=payload, proxy=PROXY) as resp:
        data = await resp.json()
        if resp.status != 200 or not data.get("ok"):
            raise RuntimeError(f"Telegram {method} {resp.status}: {data}")
        return data.get("result")


async def send_message(session, chat_id: int, text: str):
    for i in range(0, len(text), 4000):
        await tg_post(session, "sendMessage", {"chat_id": chat_id, "text": text[i:i + 4000]})


async def ask_gemini(session, prompt: str) -> str:
    payload = {"contents": [{"parts": [{"text": prompt}]}]}
    req_timeout = aiohttp.ClientTimeout(total=30)
    for model in ("gemini-flash-lite-latest", "gemini-3.5-flash-lite"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        try:
            async with session.post(url, json=payload, proxy=PROXY, timeout=req_timeout) as resp:
                data = await resp.json()
                if resp.status == 200:
                    return data["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception as e:
            print(f"Gemini {model} failed: {e}", flush=True)
    raise RuntimeError("Gemini failed")


async def ask_ai(session, user_id: int, text: str) -> str:
    history = histories.setdefault(user_id, [])
    history.append({"role": "user", "content": text})
    history[:] = history[-MAX_HISTORY:]
    lines = [SYSTEM_PROMPT, ""]
    for m in history:
        who = "User" if m["role"] == "user" else "Assistant"
        lines.append(f"{who}: {m['content']}")
    lines.append("Assistant:")
    prompt = "\n".join(lines)
    try:
        answer = await ask_gemini(session, prompt)
    except Exception as e:
        print(f"AI error: {e}", flush=True)
        return "দুঃখিত, AI এখন ব্যস্ত আছে। একটু পর আবার চেষ্টা করুন।"
    history.append({"role": "assistant", "content": answer})
    history[:] = history[-MAX_HISTORY:]
    return answer


async def handle_message(session, message: dict):
    chat_id = message["chat"]["id"]
    user_id = message.get("from", {}).get("id", chat_id)
    text = (message.get("text") or "").strip()
    if not text:
        return
    if text in ("/start", "/help"):
        await send_message(session, chat_id, "👋 হাই! আমি তোমার AI বট। যেকোনো কিছু বলতে পারো।")
        return
    if text in ("/new", "/clear"):
        histories.pop(user_id, None)
        await send_message(session, chat_id, "✨ নতুন চ্যাট শুরু হলো। বলো, কী করতে পারি?")
        return
    low = text.lower()
    if low in ("hi", "hii", "hiii", "hello", "hey", "হাই", "হ্যালো", "নমস্কার"):
        await send_message(session, chat_id, "হাই! 👋 কেমন আছো? বলো, আজ কী করতে পারি তোমার জন্য?")
        return
    if low in ("yes", "yeah", "yep", "ok", "okay", "হ্যাঁ", "ঠিক আছে", "ঠিক"):
        await send_message(session, chat_id, "ঠিক আছে! 👍 বলো, আর কী করতে পারি?")
        return
    if low in ("no", "না"):
        await send_message(session, chat_id, "ঠিক আছে, কোনো সমস্যা নেই। আর কিছু লাগলে বলো।")
        return
    if low in ("thanks", "thank you", "ধন্যবাদ"):
        await send_message(session, chat_id, "স্বাগতম! 😊 আর কিছু লাগলে বলো।")
        return
    answer = await ask_ai(session, user_id, text)
    await send_message(session, chat_id, answer)


async def webhook_handler(request):
    data = await request.json()
    message = data.get("message")
    if message:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as session:
            try:
                await handle_message(session, message)
            except Exception as e:
                print(f"webhook handle error: {e}", flush=True)
    return web.json_response({"ok": True})


async def health_handler(request):
    return web.json_response({"ok": True, "bot": "TG_SOURAV_AI_BOT"})


async def on_startup(app):
    # Webhook সেট করা — Render-এ WEBHOOK_URL env var বসাতে হবে
    if WEBHOOK_URL:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
            try:
                await tg_post(session, "setWebhook", {"url": WEBHOOK_URL.rstrip("/") + "/webhook"})
                print(f"Webhook set: {WEBHOOK_URL}/webhook", flush=True)
            except Exception as e:
                print(f"setWebhook failed: {e}", flush=True)


app = web.Application()
app.router.add_post("/webhook", webhook_handler)
app.router.add_get("/health", health_handler)
app.router.add_get("/", health_handler)
app.on_startup.append(on_startup)

if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("TELEGRAM_BOT_TOKEN সেট করা হয়নি।")
    web.run_app(app, host="0.0.0.0", port=PORT)
