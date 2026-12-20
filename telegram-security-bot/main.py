"""
Main entry point — bot yahan se start hota hai. Sab handlers yaha register hote hain.
 
Chalane ke liye:
    pip install -r requirements.txt
    export BOT_TOKEN="your-bot-token-here"     (ya config.py mein seedha likh do)
    python main.py
"""
 
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
 
from telegram import Update, BotCommand
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler,
    ChatJoinRequestHandler, ChatMemberHandler, ContextTypes, filters,
)
 
import database as db
from config import BOT_TOKEN
 
from handlers.setup import start_command, help_command, rules_command, get_file_id_command
from handlers.settings import settings_command, settings_toggle_callback, settings_close_callback, setlanguage_command, setlanguage_callback, setchannel_command, setgroup_command, setlogchat_command
from handlers.admin import add_admin_command, remove_admin_command, ban_command, unban_command, mute_command, unmute_command, warn_command, delete_command, remove_warning_callback, warning_status_callback
from handlers.welcome import auto_accept_join_request, welcome_new_member, member_left, chat_member_update, bot_added_to_group, language_callback, language_command
from handlers.force_join import force_join_check, verify_callback
from handlers.moderation import moderation_check
from handlers.anti_forward import anti_forward_check
from handlers.bot_link_cleaner import bot_link_cleaner_check
from handlers.user_tracker import track_users, track_private_user
from handlers.broadcast import broadcast_command, broadcast_callback
from handlers.bio_link import bio_link_check
from handlers.media_filter import media_moderation_check
from handlers.owner import stats_command, groups_command
from handlers.daily_tag import settagtime_command
 
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)
 
 
async def handle_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Har normal group message yaha se guzarta hai: bot-link cleaner -> anti-forward -> bio-link notice -> force join -> moderation -> media check."""
    if not update.effective_message or update.effective_chat.type not in ("group", "supergroup"):
        return
 
    # Sabse pehle: doosre bot ka link wala message (jaise /broadcast promotion) ho to chup-chaap delete
    try:
        if not await bot_link_cleaner_check(update, context):
            return
    except Exception:
        logger.exception("bot_link_cleaner failed")
 
    # User ko database mein save karo (sender + mentions). Sirf save, kabhi message nahi rokta.
    try:
        await track_users(update, context)
    except Exception:
        logger.exception("track_users failed")
 
    # Sabse pehle: normal member ka forward ho to turant delete (owner/admin exempt)
    allowed = await anti_forward_check(update, context)
    if not allowed:
        return
 
    # Bio mein link ho to user + owner ko bata do (message nahi rokta)
    await bio_link_check(update, context)
 
    allowed = await force_join_check(update, context)
    if not allowed:
        return
 
    allowed = await moderation_check(update, context)
    if not allowed:
        return
 
    await media_moderation_check(update, context)
 
 
class _HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Bot is running.")
 
    def log_message(self, format, *args):
        pass  # HTTP request logs spam na kare
 
 
def _run_dummy_web_server():
    """
    Render (Web Service) ko ek open port chahiye hota hai, warna port-scan
    timeout warning deta rehta hai. Ye bas ek chhota HTTP server hai jo
    'Bot is running.' bolta hai — bot ke asli kaam (polling) se iska koi
    lena dena nahi, ye sirf background thread mein chalta hai.
    """
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), _HealthCheckHandler)
    server.serve_forever()
 
 
async def _post_init(application):
    """
    Bot ki command list Telegram ko batata hai, taaki '/' type karte hi
    description ke saath list dikhe. Agar group mein kai bots hain, to
    Telegram khud '@BotUsername' add karke alag se dikhata hai jab aap
    command select karte ho.
    """
    await application.bot.set_my_commands([
        BotCommand("start", "Show bot info / setup in this group"),
        BotCommand("help", "Show help and available commands"),
        BotCommand("settings", "Open group settings (admins only)"),
        BotCommand("setchannel", "Set required channel for Force Join (admins)"),
        BotCommand("setgroup", "Set required group for Force Join (admins)"),
        BotCommand("setlanguage", "Set the group's default language (admins)"),
        BotCommand("setlogchat", "Set the chat for security logs (admins)"),
        BotCommand("settagtime", "Set a Daily Tag time, e.g. /settagtime night 10:30 PM (admins)"),
        BotCommand("ban", "Ban a user (reply to their message)"),
        BotCommand("unban", "Unban a user (reply to their message)"),
        BotCommand("mute", "Mute a user (reply to their message)"),
        BotCommand("unmute", "Unmute a user (reply to their message)"),
        BotCommand("warn", "Warn a user (reply to their message)"),
        BotCommand("delete", "Delete a message (reply, admins only)"),
        BotCommand("addadmin", "Give a user bot-admin permissions (reply)"),
        BotCommand("removeadmin", "Remove a user's bot-admin permissions (reply)"),
        BotCommand("getfileid", "Get the file_id of a photo/video/document (reply)"),
    ])
 
 
def build_application():
    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .connect_timeout(30)
        .read_timeout(30)
        .get_updates_connect_timeout(30)
        .get_updates_read_timeout(30)
        .post_init(_post_init)
        .build()
    )
 
    # Core commands
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("rules", rules_command))
    app.add_handler(CommandHandler("getfileid", get_file_id_command))
    app.add_handler(CommandHandler("settings", settings_command))
    app.add_handler(CommandHandler("setlanguage", setlanguage_command))
    app.add_handler(CommandHandler("setchannel", setchannel_command))
    app.add_handler(CommandHandler("setgroup", setgroup_command))
    app.add_handler(CommandHandler("setlogchat", setlogchat_command))
    app.add_handler(CommandHandler("settagtime", settagtime_command))
 
    # Admin commands
    app.add_handler(CommandHandler("addadmin", add_admin_command))
    app.add_handler(CommandHandler("removeadmin", remove_admin_command))
    app.add_handler(CommandHandler("ban", ban_command))
    app.add_handler(CommandHandler("unban", unban_command))
    app.add_handler(CommandHandler("mute", mute_command))
    app.add_handler(CommandHandler("unmute", unmute_command))
    app.add_handler(CommandHandler("warn", warn_command))
    app.add_handler(CommandHandler("delete", delete_command))
 
    # Bot-owner commands (sirf OWNER_ID)
    app.add_handler(CommandHandler("stats", stats_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("groups", groups_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("broadcast", broadcast_command, filters=filters.ChatType.PRIVATE))
 
    # Join requests (auto accept)
    app.add_handler(ChatJoinRequestHandler(auto_accept_join_request))
 
    # New member / left member
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, welcome_new_member))
    app.add_handler(MessageHandler(filters.StatusUpdate.LEFT_CHAT_MEMBER, member_left))
 
    # chat_member updates: jin groups mein 'joined/left' service message nahi aata wahan welcome/goodbye yahin se
    app.add_handler(ChatMemberHandler(chat_member_update, ChatMemberHandler.CHAT_MEMBER))
 
    # Bot ko kisi group mein add kiya jaye to intro message (photo + 'Add me' button)
    app.add_handler(ChatMemberHandler(bot_added_to_group, ChatMemberHandler.MY_CHAT_MEMBER))
 
    # Normal group messages -> force join + moderation + media checks
    app.add_handler(MessageHandler(
        filters.ChatType.GROUPS & ~filters.StatusUpdate.ALL,
        handle_group_message,
    ))
 
    # Bot ko private mein /start / message karne wale users save (broadcast ke liye) — alag group mein, kisi handler ko nahi rokta
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE, track_private_user), group=1)
 
    # Callback buttons
    app.add_handler(CallbackQueryHandler(broadcast_callback, pattern="^bc_(send|cancel|continue)$"))
    app.add_handler(CallbackQueryHandler(remove_warning_callback, pattern="^rmwarn:"))
    app.add_handler(CallbackQueryHandler(warning_status_callback, pattern="^wstat:"))
    app.add_handler(CallbackQueryHandler(settings_toggle_callback, pattern="^toggle_"))
    app.add_handler(CallbackQueryHandler(settings_close_callback, pattern="^close_settings$"))
    app.add_handler(CallbackQueryHandler(language_callback, pattern="^setlang_"))
    app.add_handler(CallbackQueryHandler(setlanguage_callback, pattern="^grplang_"))
    app.add_handler(CallbackQueryHandler(verify_callback, pattern="^force_join_verify$"))
    return app
 
 
def main():
    threading.Thread(target=_run_dummy_web_server, daemon=True).start()
    db.init_db()
    app = build_application()
    logger.info("Bot starting...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)
 
 
if __name__ == "__main__":
    main()
  
 
 
 
 
 
