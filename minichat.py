"""
MiniChat — Telegram anonymous text-chat bot
Python 3.11+ | aiogram 3 | aiosqlite

Install:
    pip install -U aiogram aiosqlite

Linux/macOS:
    export BOT_TOKEN="YOUR_BOT_TOKEN"
    export ADMIN_ID="8939059429"
    python minichat.py

Windows PowerShell:
    $env:BOT_TOKEN="YOUR_BOT_TOKEN"
    $env:ADMIN_ID="8939059429"
    python minichat.py

Important:
- This version is text-only. Photo exchange is intentionally not enabled.
- Users are told that messages may be reviewed by the administrator for safety.
- Admin review is limited to active chats and reported conversations.
- Keep BOT_TOKEN secret. Do not paste it into public chats.
- Stars prices below are examples; set the actual Stars amounts before launch.
"""

import asyncio
import logging
import os
import time
from datetime import datetime, timezone

import aiosqlite
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    LabeledPrice, PreCheckoutQuery
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "8939059429"))
DB_PATH = os.getenv("DB_PATH", "minichat.sqlite3")

# Prices are Telegram Stars (XTR), NOT rubles. Adjust before publishing.
PLANS = {
    "1m": {"label": "1 месяц", "days": 30, "stars": 50},
    "2m": {"label": "2 месяца", "days": 60, "stars": 95},
    "3m": {"label": "3 месяца", "days": 90, "stars": 140},
    "6m": {"label": "6 месяцев", "days": 180, "stars": 260},
    "12m": {"label": "12 месяцев", "days": 365, "stars": 490},
}

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("minichat")

bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML)) if BOT_TOKEN else None
dp = Dispatcher()

# Runtime state: active conversations and waiting queue.
# Messages are also saved in SQLite so an administrator can review an active
# conversation or the context of a report. Users are informed about this.
waiting: list[int] = []
sessions: dict[int, dict] = {}
pending_report_reason: set[int] = set()
pending_support_message: set[int] = set()
pending_admin_reply: dict[int, int] = {}


def kb_main():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔎 Найти собеседника", callback_data="find")],
        [InlineKeyboardButton(text="⏭ Следующий", callback_data="next"),
         InlineKeyboardButton(text="⏹ Завершить", callback_data="stop")],
        [InlineKeyboardButton(text="🚨 Пожаловаться", callback_data="report")],
        [InlineKeyboardButton(text="🏆 Топ по времени", callback_data="top"),
         InlineKeyboardButton(text="💎 ANON PRO", callback_data="pro")],
        [InlineKeyboardButton(text="🆘 Поддержка", callback_data="support"),
         InlineKeyboardButton(text="📜 Правила", callback_data="rules")],
    ])


def kb_admin():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚨 Открытые жалобы", callback_data="admin:reports")],
        [InlineKeyboardButton(text="💬 Активные чаты", callback_data="admin:chats")],
        [InlineKeyboardButton(text="🔎 Найти пользователя", callback_data="admin:find")],
        [InlineKeyboardButton(text="📊 Статистика", callback_data="admin:stats")],
    ])


def kb_report(report_id: int):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏳ Бан 1 час", callback_data=f"ban:1:{report_id}"),
         InlineKeyboardButton(text="🕐 Бан 24 часа", callback_data=f"ban:24:{report_id}")],
        [InlineKeyboardButton(text="🔴 Навсегда", callback_data=f"ban:0:{report_id}")],
        [InlineKeyboardButton(text="💬 Контекст переписки", callback_data=f"reportctx:{report_id}")],
        [InlineKeyboardButton(text="✅ Отклонить жалобу", callback_data=f"reject:{report_id}")],
    ])


def kb_admin_reply(user_id: int):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✉️ Ответить", callback_data=f"adminreply:{user_id}")],
        [InlineKeyboardButton(text="👤 Управление пользователем", callback_data=f"manage:{user_id}")],
    ])


def kb_user_actions(user_id: int):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏳ Бан 1 час", callback_data=f"userban:1:{user_id}"),
         InlineKeyboardButton(text="🕐 Бан 24 часа", callback_data=f"userban:24:{user_id}")],
        [InlineKeyboardButton(text="🔴 Навсегда", callback_data=f"userban:0:{user_id}"),
         InlineKeyboardButton(text="✅ Разбан", callback_data=f"unban:{user_id}")],
        [InlineKeyboardButton(text="⛔ Завершить чат", callback_data=f"closeuser:{user_id}")],
    ])


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY,
            username TEXT DEFAULT '',
            first_name TEXT DEFAULT '',
            joined_at INTEGER NOT NULL,
            pro_until INTEGER NOT NULL DEFAULT 0,
            banned_until INTEGER NOT NULL DEFAULT 0,
            total_seconds INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_key TEXT NOT NULL,
            sender_id INTEGER NOT NULL,
            recipient_id INTEGER NOT NULL,
            body TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_key, id);
        CREATE TABLE IF NOT EXISTS reports(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reporter_id INTEGER NOT NULL,
            reported_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
        );
        CREATE TABLE IF NOT EXISTS blocks(
            user_id INTEGER NOT NULL,
            blocked_id INTEGER NOT NULL,
            PRIMARY KEY(user_id, blocked_id)
        );
        CREATE TABLE IF NOT EXISTS payments(
            charge_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            plan TEXT NOT NULL,
            paid_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS support_bans(
            user_id INTEGER PRIMARY KEY,
            banned_until INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS support_messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            body TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            direction TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS admin_actions(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_id INTEGER NOT NULL,
            target_id INTEGER,
            action TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );
        """)
        await db.commit()


async def register(user):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
        INSERT INTO users(user_id, username, first_name, joined_at)
        VALUES(?,?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET
          username=excluded.username, first_name=excluded.first_name
        """, (user.id, user.username or "", user.first_name or "", int(time.time())))
        await db.commit()


async def user_row(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
        return await cur.fetchone()


async def blocked_status(user_id):
    row = await user_row(user_id)
    if not row:
        return False, 0
    until = int(row["banned_until"])
    return (until == -1 or until > int(time.time())), until


async def allowed(message: Message):
    banned, until = await blocked_status(message.from_user.id)
    if banned:
        if until == -1:
            await message.answer("⛔ Твой доступ заблокирован навсегда. Если это ошибка, обратись к администратору.")
        else:
            mins = max(1, (until - int(time.time()) + 59) // 60)
            await message.answer(f"⛔ Доступ временно ограничен. Осталось примерно {mins} мин.")
        return False
    return True


async def save_admin_action(target_id, action):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO admin_actions(admin_id,target_id,action,created_at) VALUES(?,?,?,?)",
            (ADMIN_ID, target_id, action, int(time.time()))
        )
        await db.commit()


async def remove_waiting(user_id):
    while user_id in waiting:
        waiting.remove(user_id)


async def end_chat(user_id, notify=True):
    session = sessions.pop(user_id, None)
    await remove_waiting(user_id)
    if not session:
        return
    peer = session["peer"]
    sessions.pop(peer, None)
    elapsed = max(0, int(time.time()) - session["started"])
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE users SET total_seconds=total_seconds+? WHERE user_id=?", (elapsed, user_id))
        await db.execute("UPDATE users SET total_seconds=total_seconds+? WHERE user_id=?", (elapsed, peer))
        await db.commit()
    if notify:
        try:
            await bot.send_message(peer, "⏹ Диалог завершён.", reply_markup=kb_main())
        except Exception:
            pass


async def find_match(user_id, message):
    await remove_waiting(user_id)
    async with aiosqlite.connect(DB_PATH) as db:
        for candidate in list(waiting):
            cur = await db.execute("""
                SELECT
                  EXISTS(SELECT 1 FROM blocks WHERE user_id=? AND blocked_id=?) OR
                  EXISTS(SELECT 1 FROM blocks WHERE user_id=? AND blocked_id=?)
            """, (user_id, candidate, candidate, user_id))
            if (await cur.fetchone())[0]:
                continue
            waiting.remove(candidate)
            now = int(time.time())
            key = f"{min(user_id,candidate)}:{max(user_id,candidate)}:{now}"
            sessions[user_id] = {"peer": candidate, "started": now, "key": key}
            sessions[candidate] = {"peer": user_id, "started": now, "key": key}
            await message.answer("✅ Собеседник найден! Общайся уважительно. Команды: /stop, /next, /report.")
            try:
                await bot.send_message(candidate, "✅ Собеседник найден! Общайся уважительно. Команды: /stop, /next, /report.")
            except Exception:
                await end_chat(user_id, notify=False)
                await message.answer("Не удалось подключить собеседника. Попробуй ещё раз.")
            return
    waiting.append(user_id)
    await message.answer("🔎 Ищем собеседника. Я сообщу, когда найдётся собеседник.", reply_markup=kb_main())


async def forward_text(message: Message):
    uid = message.from_user.id
    if uid not in sessions:
        return False
    if message.text and message.text.startswith("/"):
        return False
    peer = sessions[uid]["peer"]
    key = sessions[uid]["key"]
    body = message.text or ""
    if not body:
        await message.answer("В этой версии поддерживаются только текстовые сообщения.")
        return True
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO messages(chat_key,sender_id,recipient_id,body,created_at) VALUES(?,?,?,?,?)",
            (key, uid, peer, body[:3000], int(time.time()))
        )
        await db.commit()
    try:
        await bot.send_message(peer, f"<b>Собеседник:</b>\n{body[:3000]}")
    except Exception:
        await message.answer("Не удалось доставить сообщение. Диалог завершён.")
        await end_chat(uid, notify=False)
    return True


@dp.message(CommandStart())
async def cmd_start(message: Message):
    await register(message.from_user)
    if not await allowed(message):
        return
    await message.answer(
        "<b>🟠 Добро пожаловать в MiniChat!</b>\n\n"
        "Здесь можно общаться анонимно посредством текста.\n"
        "<b>Важно:</b> сообщения могут сохраняться и просматриваться администратором "
        "при жалобах или для проверки безопасности. Не отправляй личные данные, адрес, "
        "телефон, пароли, фотографии документов и деньги.\n\n"
        "Используя бота, ты соглашаешься с этими правилами.",
        reply_markup=kb_main()
    )


@dp.callback_query(F.data == "find")
async def cb_find(call: CallbackQuery):
    if not await allowed_message_user(call):
        await call.answer()
        return
    if call.from_user.id in sessions:
        await call.answer("Ты уже в диалоге.", show_alert=True)
        return
    await find_match(call.from_user.id, call.message)
    await call.answer()


async def allowed_message_user(call):
    banned, until = await blocked_status(call.from_user.id)
    if banned:
        await call.message.answer("⛔ Доступ ограничен.")
        return False
    return True


@dp.callback_query(F.data.in_({"stop", "next"}))
async def cb_stop_next(call: CallbackQuery):
    uid = call.from_user.id
    await end_chat(uid)
    if call.data == "next":
        await find_match(uid, call.message)
    else:
        await call.message.answer("Диалог завершён.", reply_markup=kb_main())
    await call.answer()


@dp.message(Command("stop"))
async def cmd_stop(message: Message):
    await end_chat(message.from_user.id)
    await message.answer("Диалог завершён.", reply_markup=kb_main())


@dp.message(Command("next"))
async def cmd_next(message: Message):
    if not await allowed(message):
        return
    await end_chat(message.from_user.id)
    await find_match(message.from_user.id, message)


@dp.callback_query(F.data == "report")
async def cb_report(call: CallbackQuery):
    if call.from_user.id not in sessions:
        await call.answer("Сначала найди собеседника.", show_alert=True)
        return
    pending_report_reason.add(call.from_user.id)
    await call.message.answer("Напиши причину жалобы одним сообщением. Не добавляй личные данные.")
    await call.answer()


@dp.message(Command("report"))
async def cmd_report(message: Message):
    if message.from_user.id not in sessions:
        await message.answer("Сейчас у тебя нет активного диалога.")
        return
    pending_report_reason.add(message.from_user.id)
    await message.answer("Напиши причину жалобы следующим сообщением.")


@dp.callback_query(F.data == "support")
async def support_start(call: CallbackQuery):
    uid = call.from_user.id
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT banned_until FROM support_bans WHERE user_id=?", (uid,))
        row = await cur.fetchone()
    if row and (row[0] == -1 or row[0] > int(time.time())):
        await call.answer("Тебе временно недоступна поддержка.", show_alert=True)
        return
    pending_support_message.add(uid)
    await call.message.answer(
        "🆘 Напиши сообщение для поддержки одним текстовым сообщением. "
        "Не отправляй пароли, коды входа, адрес или другие личные данные."
    )
    await call.answer()


@dp.message()
async def all_messages(message: Message):
    uid = message.from_user.id
    await register(message.from_user)

    if uid == ADMIN_ID and uid in pending_admin_reply:
        if message.text and message.text.strip() == "/cancelreply":
            pending_admin_reply.pop(uid, None)
            await message.answer("Режим ответа отменён.")
            return
        target = pending_admin_reply.pop(uid)
        reply_text = (message.text or "").strip()
        if not reply_text:
            await message.answer("Отправь ответ обычным текстовым сообщением. Для отмены — /cancelreply.")
            return
        try:
            await bot.send_message(target, f"💬 <b>Сообщение от администратора:</b>\n{reply_text[:3000]}")
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute(
                    "INSERT INTO support_messages(user_id,body,created_at,direction) VALUES(?,?,?,?)",
                    (target, reply_text[:3000], int(time.time()), "admin_to_user")
                )
                await db.commit()
            await message.answer(f"✅ Ответ пользователю {target} отправлен.")
        except Exception as exc:
            log.warning("Could not send admin reply to %s: %s", target, exc)
            await message.answer("❌ Не удалось доставить сообщение. Возможно, пользователь не запускал бота или заблокировал его.")
        return

    # Admin commands are handled here because the catch-all message handler
    # is registered before some command handlers.
    if uid == ADMIN_ID and message.text:
        parts = message.text.strip().split(maxsplit=2)
        command = parts[0].lower()
        if command == "/admin":
            await message.answer("👑 <b>MiniChat — админ-панель</b>", reply_markup=kb_admin())
            return
        if command == "/user" and len(parts) == 2 and parts[1].isdigit():
            target = int(parts[1])
            row = await user_row(target)
            if not row:
                await message.answer("Пользователь не найден.")
            else:
                await message.answer(
                    f"👤 ID: <code>{target}</code>\\nИмя: {row['first_name']}\\n"
                    f"Username: @{row['username'] or 'нет'}\\n"
                    f"Время общения: {row['total_seconds']//60} мин.",
                    reply_markup=kb_user_actions(target)
                )
            return
        if command == "/reply" and len(parts) == 3 and parts[1].isdigit():
            target, reply_text = int(parts[1]), parts[2]
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute(
                    "INSERT INTO support_messages(user_id,body,created_at,direction) VALUES(?,?,?,?)",
                    (target, reply_text[:3000], int(time.time()), "admin_to_user")
                )
                await db.commit()
            try:
                await bot.send_message(target, f"🆘 <b>Ответ поддержки:</b>\\n{reply_text[:3000]}")
                await message.answer("✅ Ответ отправлен.")
            except Exception:
                await message.answer("Не удалось доставить ответ пользователю.")
            return
        if command in ("/supportban", "/supportunban") and len(parts) >= 2 and parts[1].isdigit():
            target = int(parts[1])
            async with aiosqlite.connect(DB_PATH) as db:
                if command == "/supportban":
                    hours = int(parts[2]) if len(parts) == 3 and parts[2].isdigit() else 0
                    until = -1 if hours <= 0 else int(time.time()) + hours * 3600
                    await db.execute(
                        "INSERT INTO support_bans(user_id,banned_until) VALUES(?,?) "
                        "ON CONFLICT(user_id) DO UPDATE SET banned_until=excluded.banned_until",
                        (target, until)
                    )
                    await db.commit()
                    await message.answer(
                        f"⛔ Пользователь {target} заблокирован в поддержке " +
                        ("навсегда." if until == -1 else f"на {hours} ч.")
                    )
                else:
                    await db.execute("DELETE FROM support_bans WHERE user_id=?", (target,))
                    await db.commit()
                    await message.answer(f"✅ Блокировка поддержки для {target} снята.")
            await save_admin_action(target, command)
            return
        if command == "/supportban":
            await message.answer("Использование: /supportban ID [часы]. Без часов — навсегда.")
            return
        if command == "/supportunban":
            await message.answer("Использование: /supportunban ID")
            return

    if uid in pending_support_message:
        pending_support_message.discard(uid)
