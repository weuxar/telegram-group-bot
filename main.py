import os
import sqlite3
import time
import asyncio

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)

TOKEN = os.getenv("BOT_TOKEN")

db = sqlite3.connect("bot.db", check_same_thread=False)
db.execute("""
CREATE TABLE IF NOT EXISTS users (
    chat INTEGER,
    user INTEGER,
    name TEXT,
    messages INTEGER,
    PRIMARY KEY(chat, user)
)
""")
db.commit()

votes = {}

async def track(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user or not update.effective_chat:
        return

    user = update.effective_user
    chat = update.effective_chat.id

    db.execute("""
    INSERT INTO users VALUES (?, ?, ?, 1)
    ON CONFLICT(chat, user)
    DO UPDATE SET name=excluded.name,
    messages=messages+1
    """, (chat, user.id, user.full_name))

    db.commit()


async def all_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat.id

    users = db.execute(
        "SELECT user, name FROM users WHERE chat=?",
        (chat,)
    ).fetchall()

    if not users:
        await update.message.reply_text("Пока нет зарегистрированных участников.")
        return

    text = "📢 <b>ВНИМАНИЕ ВСЕМ!</b>\n\n"

    for user_id, name in users:
        text += f"👤 <a href='tg://user?id={user_id}'>{name}</a>\n"

    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML
    )


async def statistics(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat.id

    users = db.execute("""
    SELECT name, messages FROM users
    WHERE chat=?
    ORDER BY messages DESC
    LIMIT 20
    """, (chat,)).fetchall()

    if not users:
        await update.message.reply_text("Статистика пока пустая.")
        return

    text = "📊 <b>СТАТИСТИКА ГРУППЫ</b>\n\n"

    for i, (name, count) in enumerate(users, 1):
        text += f"{i}. {name} — {count} сообщений\n"

    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML
    )


async def vote_mute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message

    if not message.reply_to_message:
        await message.reply_text(
            "Ответь на сообщение пользователя командой /vote"
        )
        return

    target = message.reply_to_message.from_user

    if target.id == message.from_user.id:
        await message.reply_text("Нельзя голосовать против себя.")
        return

    chat = update.effective_chat.id
    key = (chat, target.id)

    if key in votes:
        await message.reply_text("Голосование за этого пользователя уже идёт.")
        return

    votes[key] = {
        "yes": set(),
        "no": set(),
        "target": target,
        "message": None
    }

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👍 За мут", callback_data=f"yes:{target.id}"),
            InlineKeyboardButton("👎 Против", callback_data=f"no:{target.id}")
        ]
    ])

    msg = await message.reply_text(
        f"🗳 <b>ГОЛОСОВАНИЕ ЗА МУТ</b>\n\n"
        f"👤 Цель: {target.full_name}\n"
        f"⏱ Длительность мута: 1 минута\n"
        f"⌛ Голосование: 60 секунд",
        reply_markup=keyboard,
        parse_mode=ParseMode.HTML
    )

    votes[key]["message"] = msg.message_id

    asyncio.create_task(finish_vote(context, chat, target.id))


async def vote_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    action, target_id = query.data.split(":")
    target_id = int(target_id)

    key = (query.message.chat.id, target_id)

    if key not in votes:
        await query.answer("Голосование завершено.", show_alert=True)
        return

    voter = query.from_user.id
    data = votes[key]

    data["yes"].discard(voter)
    data["no"].discard(voter)

    if action == "yes":
        data["yes"].add(voter)
    else:
        data["no"].add(voter)

    await query.edit_message_reply_markup(
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    f"👍 За ({len(data['yes'])})",
                    callback_data=f"yes:{target_id}"
                ),
                InlineKeyboardButton(
                    f"👎 Против ({len(data['no'])})",
                    callback_data=f"no:{target_id}"
                )
            ]
        ])
    )


async def finish_vote(context, chat, target_id):
    await asyncio.sleep(60)

    key = (chat, target_id)

    if key not in votes:
        return

    data = votes.pop(key)

    yes = len(data["yes"])
    no = len(data["no"])

    if yes >= 3 and yes > no:
        try:
            await context.bot.restrict_chat_member(
                chat_id=chat,
                user_id=target_id,
                permissions={
                    "can_send_messages": False
                },
                until_date=int(time.time()) + 60
            )

            result = "🔇 Пользователь получил мут на 1 минуту."

        except Exception:
            result = (
                "⚠️ Голосование прошло, но Telegram не разрешил "
                "выдать мут. Возможно, пользователь является администратором."
            )
    else:
        result = "❌ Голосов недостаточно. Мут не выдан."

    try:
        await context.bot.send_message(
            chat,
            f"🏁 <b>ГОЛОСОВАНИЕ ЗАВЕРШЕНО</b>\n\n"
            f"👍 За: {yes}\n"
            f"👎 Против: {no}\n\n{result}",
            parse_mode=ParseMode.HTML
        )
    except Exception:
        pass


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 Бот управления группой запущен!\n\n"
        "/all — упомянуть участников\n"
        "/stats — статистика сообщений\n"
        "/vote — голосование за мут (ответом на сообщение)"
    )


async def main():
    if not TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN")

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("all", all_users))
    app.add_handler(CommandHandler("stats", statistics))
    app.add_handler(CommandHandler("vote", vote_mute))
    app.add_handler(CallbackQueryHandler(vote_button))
    app.add_handler(
        MessageHandler(
            filters.ALL & ~filters.StatusUpdate.ALL,
            track
        ),
        group=1
    )

    print("Бот запущен!")
    await app.initialize()
    await app.start()
    await app.updater.start_polling()
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
