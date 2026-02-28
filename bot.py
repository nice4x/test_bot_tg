import asyncio
import logging
import os
import re
import tempfile
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from dotenv import load_dotenv
from yt_dlp import YoutubeDL


logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


URL_RE = re.compile(r"^https?://", re.IGNORECASE)

VIDEO_QUALITY_OPTIONS = [
    ("360p", "360"),
    ("720p", "720"),
    ("1080p", "1080"),
    ("Лучшее", "best"),
]
MP3_QUALITY_OPTIONS = [
    ("128 kbps", "128"),
    ("192 kbps", "192"),
    ("320 kbps", "320"),
]


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Скачать видео MP4", callback_data="mode:mp4")],
            [InlineKeyboardButton("Получить MP3", callback_data="mode:mp3")],
        ]
    )


def quality_keyboard(mode: str) -> InlineKeyboardMarkup:
    options = VIDEO_QUALITY_OPTIONS if mode == "mp4" else MP3_QUALITY_OPTIONS
    buttons = [[InlineKeyboardButton(label, callback_data=f"quality:{value}")] for label, value in options]
    buttons.append([InlineKeyboardButton("Назад", callback_data="back:menu")])
    return InlineKeyboardMarkup(buttons)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.clear()
    await update.effective_message.reply_text(
        "Выбери, что нужно сделать:",
        reply_markup=main_menu_keyboard(),
    )


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return

    await query.answer()
    data = query.data or ""

    if data == "back:menu":
        context.user_data.clear()
        await query.edit_message_text("Выбери, что нужно сделать:", reply_markup=main_menu_keyboard())
        return

    if data.startswith("mode:"):
        mode = data.split(":", 1)[1]
        context.user_data["mode"] = mode
        context.user_data.pop("quality", None)
        title = "Выбери качество видео:" if mode == "mp4" else "Выбери качество MP3:"
        await query.edit_message_text(title, reply_markup=quality_keyboard(mode))
        return

    if data.startswith("quality:"):
        quality = data.split(":", 1)[1]
        mode = context.user_data.get("mode")
        if mode not in {"mp4", "mp3"}:
            await query.edit_message_text("Сначала выбери режим.", reply_markup=main_menu_keyboard())
            return
        context.user_data["quality"] = quality
        await query.edit_message_text(
            f"Режим: {mode.upper()}, качество: {quality}.\n"
            "Теперь отправь ссылку на YouTube или TikTok."
        )
        return


def download_media(url: str, mode: str, quality: str) -> tuple[Path, str]:
    temp_dir = tempfile.mkdtemp(prefix="tg_dl_")
    output_template = str(Path(temp_dir) / "%(title).120s.%(ext)s")

    if mode == "mp4":
        if quality == "best":
            fmt = "bestvideo+bestaudio/best"
        else:
            fmt = f"bestvideo[height<={quality}]+bestaudio/best[height<={quality}]"
        ydl_opts = {
            "format": fmt,
            "outtmpl": output_template,
            "merge_output_format": "mp4",
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
        }
    else:
        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": output_template,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": quality,
                }
            ],
        }

    with YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        file_path = Path(ydl.prepare_filename(info))
        if mode == "mp3":
            file_path = file_path.with_suffix(".mp3")
        else:
            file_path = file_path.with_suffix(".mp4")
        title = info.get("title") or "file"

    if not file_path.exists():
        files = sorted(Path(temp_dir).glob("*"), key=lambda p: p.stat().st_size, reverse=True)
        if not files:
            raise FileNotFoundError("Файл не найден после загрузки.")
        file_path = files[0]

    return file_path, title


async def on_link(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None or not message.text:
        return

    mode = context.user_data.get("mode")
    quality = context.user_data.get("quality")
    if mode not in {"mp4", "mp3"} or not quality:
        await message.reply_text(
            "Сначала выбери режим и качество через /start.",
            reply_markup=main_menu_keyboard(),
        )
        return

    url = message.text.strip()
    if not URL_RE.match(url):
        await message.reply_text("Это не похоже на ссылку. Пришли корректный URL.")
        return

    status = await message.reply_text("Загружаю, подожди...")
    try:
        file_path, title = await asyncio.to_thread(download_media, url, mode, quality)
        caption = f"{title}\nФормат: {mode.upper()} | Качество: {quality}"
        with file_path.open("rb") as media_file:
            if mode == "mp4":
                await message.reply_video(video=media_file, caption=caption)
            else:
                await message.reply_audio(audio=media_file, caption=caption, title=title)
        await status.delete()
    except Exception as exc:
        logger.exception("Ошибка загрузки: %s", exc)
        await status.edit_text(
            "Не получилось скачать файл. Проверь ссылку, доступность видео и наличие ffmpeg."
        )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "1) Нажми /start\n"
        "2) Выбери MP4 или MP3\n"
        "3) Выбери качество\n"
        "4) Отправь ссылку на YouTube/TikTok"
    )


def run() -> None:
    load_dotenv()
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("Укажи BOT_TOKEN в .env или переменной окружения.")

    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_link))

    # Python 3.14+ no longer creates a default event loop in main thread.
    asyncio.set_event_loop(asyncio.new_event_loop())
    logger.info("Bot started")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    run()
