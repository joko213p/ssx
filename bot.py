import os
import re
import logging
import tempfile
import asyncio
import subprocess
from pathlib import Path
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

TOKEN = os.environ["BOT_TOKEN"]
IG_USER = os.environ.get("IG_USERNAME", "")
IG_PASS = os.environ.get("IG_PASSWORD", "")

# ── Helpers ───────────────────────────────────────────────────────────────────

def extract_username(text: str):
    text = text.strip().rstrip("/")
    # Lien Instagram complet
    m = re.search(r"instagram\.com/([A-Za-z0-9_.]+)", text)
    if m:
        u = m.group(1)
        if u not in ("p", "reel", "reels", "stories", "explore", "accounts", "tv"):
            return u
    # @pseudo ou pseudo seul
    m = re.match(r"^@?([A-Za-z0-9_.]{3,30})$", text)
    if m:
        return m.group(1)
    return None


def ydl_auth_args():
    if IG_USER and IG_PASS:
        return ["--username", IG_USER, "--password", IG_PASS]
    return []


def choice_keyboard(username: str) -> InlineKeyboardMarkup:
    kb = [
        [
            InlineKeyboardButton("🎬 Reels", callback_data=f"reels|{username}"),
            InlineKeyboardButton("🖼️ Photos", callback_data=f"photos|{username}"),
        ],
        [
            InlineKeyboardButton("📖 Stories", callback_data=f"stories|{username}"),
            InlineKeyboardButton("⭐ Stories à la une", callback_data=f"highlights|{username}"),
        ],
        [
            InlineKeyboardButton("📦 Tout télécharger", callback_data=f"all|{username}"),
        ],
    ]
    return InlineKeyboardMarkup(kb)


async def send_files_in_dir(chat_id, context, tmpdir: str, caption: str) -> int:
    """Envoie tous les fichiers médias trouvés dans tmpdir."""
    all_files = list(Path(tmpdir).rglob("*"))
    media_files = sorted(
        [f for f in all_files if f.is_file() and f.suffix.lower() in (".mp4", ".jpg", ".jpeg", ".png", ".webp")],
        key=lambda f: f.name
    )

    if not media_files:
        await context.bot.send_message(chat_id, "❌ Aucun contenu trouvé (compte privé ou vide).")
        return 0

    count = 0
    for f in media_files:
        try:
            size_mb = f.stat().st_size / (1024 * 1024)
            if size_mb > 49:
                await context.bot.send_message(
                    chat_id,
                    f"⚠️ Fichier ignoré (trop lourd : {size_mb:.1f} Mo) : {f.name}"
                )
                continue
            suffix = f.suffix.lower()
            with open(f, "rb") as fh:
                if suffix == ".mp4":
                    await context.bot.send_video(
                        chat_id=chat_id,
                        video=fh,
                        caption=caption[:1024],
                        supports_streaming=True,
                        read_timeout=60,
                        write_timeout=60,
                    )
                else:
                    await context.bot.send_photo(
                        chat_id=chat_id,
                        photo=fh,
                        caption=caption[:1024],
                        read_timeout=60,
                        write_timeout=60,
                    )
            count += 1
        except Exception as e:
            logger.error(f"Erreur envoi {f.name}: {e}")
            await context.bot.send_message(chat_id, f"⚠️ Impossible d'envoyer {f.name}")

    return count


def run_ytdlp(args: list) -> tuple:
    """Lance yt-dlp et retourne (succès, stderr)."""
    cmd = ["yt-dlp", "--no-warnings"] + args
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        logger.info(f"yt-dlp stdout: {result.stdout[:300]}")
        if result.stderr:
            logger.warning(f"yt-dlp stderr: {result.stderr[:300]}")
        return result.returncode == 0, result.stderr
    except subprocess.TimeoutExpired:
        return False, "Timeout"
    except Exception as e:
        return False, str(e)


# ── Fonctions de téléchargement ───────────────────────────────────────────────

async def download_reels(username, chat_id, context):
    await context.bot.send_message(chat_id, f"🎬 Téléchargement des Reels de @{username}…")
    with tempfile.TemporaryDirectory() as tmpdir:
        url = f"https://www.instagram.com/{username}/reels/"
        args = [
            url,
            "-o", f"{tmpdir}/%(id)s.%(ext)s",
            "--playlist-end", "20",
            "--format", "mp4/best[ext=mp4]/best",
        ] + ydl_auth_args()
        ok, err = run_ytdlp(args)
        count = await send_files_in_dir(chat_id, context, tmpdir, f"🎬 Reel @{username}")
        if count > 0:
            await context.bot.send_message(chat_id, f"✅ {count} Reel(s) envoyé(s) !")
        elif not ok:
            await context.bot.send_message(
                chat_id,
                "❌ Impossible de récupérer les Reels.\n"
                "Le compte est peut-être privé ou Instagram bloque la requête."
            )


async def download_photos(username, chat_id, context):
    await context.bot.send_message(chat_id, f"🖼️ Téléchargement des Photos de @{username}…")
    with tempfile.TemporaryDirectory() as tmpdir:
        url = f"https://www.instagram.com/{username}/"
        args = [
            url,
            "-o", f"{tmpdir}/%(id)s.%(ext)s",
            "--playlist-end", "30",
            "--format", "jpg/best",
        ] + ydl_auth_args()
        ok, err = run_ytdlp(args)
        count = await send_files_in_dir(chat_id, context, tmpdir, f"🖼️ Photo @{username}")
        if count > 0:
            await context.bot.send_message(chat_id, f"✅ {count} photo(s) envoyée(s) !")
        elif not ok:
            await context.bot.send_message(
                chat_id,
                "❌ Impossible de récupérer les photos.\n"
                "Le compte est peut-être privé."
            )


async def download_stories(username, chat_id, context):
    if not (IG_USER and IG_PASS):
        await context.bot.send_message(
            chat_id,
            "⚠️ Les Stories nécessitent un compte Instagram connecté.\n"
            "Ajoute IG_USERNAME et IG_PASSWORD dans Railway → Variables."
        )
        return
    await context.bot.send_message(chat_id, f"📖 Téléchargement des Stories de @{username}…")
    with tempfile.TemporaryDirectory() as tmpdir:
        url = f"https://www.instagram.com/stories/{username}/"
        args = [
            url,
            "-o", f"{tmpdir}/%(id)s.%(ext)s",
        ] + ydl_auth_args()
        ok, err = run_ytdlp(args)
        count = await send_files_in_dir(chat_id, context, tmpdir, f"📖 Story @{username}")
        if count > 0:
            await context.bot.send_message(chat_id, f"✅ {count} story(ies) envoyée(s) !")
        else:
            await context.bot.send_message(chat_id, "❌ Aucune story active trouvée.")


async def download_highlights(username, chat_id, context):
    if not (IG_USER and IG_PASS):
        await context.bot.send_message(
            chat_id,
            "⚠️ Les Stories à la une nécessitent un compte Instagram connecté.\n"
            "Ajoute IG_USERNAME et IG_PASSWORD dans Railway → Variables."
        )
        return
    await context.bot.send_message(chat_id, f"⭐ Téléchargement des Stories à la une de @{username}…")
    with tempfile.TemporaryDirectory() as tmpdir:
        url = f"https://www.instagram.com/{username}/"
        args = [
            url,
            "-o", f"{tmpdir}/%(id)s.%(ext)s",
            "--extractor-args", "instagram:include_highlights=1",
        ] + ydl_auth_args()
        ok, err = run_ytdlp(args)
        count = await send_files_in_dir(chat_id, context, tmpdir, f"⭐ Highlight @{username}")
        if count > 0:
            await context.bot.send_message(chat_id, f"✅ {count} média(s) envoyé(s) !")
        else:
            await context.bot.send_message(chat_id, "❌ Aucune story à la une trouvée.")


async def download_all(username, chat_id, context):
    await download_reels(username, chat_id, context)
    await download_photos(username, chat_id, context)
    await download_stories(username, chat_id, context)
    await download_highlights(username, chat_id, context)


# ── Handlers Telegram ─────────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 Bonjour ! Je suis ton bot Instagram.\n\n"
        "📌 Envoie-moi un lien ou un pseudo :\n"
        "• https://www.instagram.com/nasa\n"
        "• @nasa\n"
        "• nasa\n\n"
        "Je te proposerai ensuite quoi télécharger 😊"
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    username = extract_username(text)
    if not username:
        await update.message.reply_text(
            "❓ Lien non reconnu. Essaie :\n"
            "• https://www.instagram.com/nasa\n"
            "• @nasa\n"
            "• nasa"
        )
        return
    await update.message.reply_text(
        f"✅ Profil détecté : @{username}\n\nQue veux-tu télécharger ?",
        reply_markup=choice_keyboard(username),
    )


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    # Sécurité : vérifier le format des données
    if "|" not in query.data:
        return

    action, username = query.data.split("|", 1)
    chat_id = update.effective_chat.id  # ✅ Correct

    await query.edit_message_text(f"⏳ Téléchargement en cours pour @{username}…")

    dispatch = {
        "reels": download_reels,
        "photos": download_photos,
        "stories": download_stories,
        "highlights": download_highlights,
        "all": download_all,
    }

    func = dispatch.get(action)
    if func:
        await func(username, chat_id, context)
    else:
        await context.bot.send_message(chat_id, "❓ Action inconnue.")


async def error_handler(update, context: ContextTypes.DEFAULT_TYPE):
    logger.error(f"Erreur: {context.error}", exc_info=context.error)
    try:
        if update and update.effective_chat:
            await context.bot.send_message(
                update.effective_chat.id,
                "❌ Une erreur inattendue s'est produite. Réessaie."
            )
    except Exception:
        pass


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_error_handler(error_handler)  # ✅ Gère toutes les erreurs proprement
    logger.info("🚀 Bot Instagram démarré !")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
