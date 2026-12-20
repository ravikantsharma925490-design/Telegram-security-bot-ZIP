"""
Admin handler — owner protection, admin permission management, block/unblock users,
aur unauthorized ban/kick/mute/command attempts se protection.
"""
 
import html
import re
import time
 
from telegram import Update, ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import ContextTypes
 
import database as db
from utils.lang import t
from handlers.logger import send_log
from config import BANNED_IMAGE, UNBANNED_IMAGE, WARNING_IMAGE, DEFAULT_WARNING_LIMIT, LINK_SPAM_RESTRICT_DAYS
 
import logging
import os as _os
 
logger = logging.getLogger(__name__)
 
_HERE = _os.path.dirname(_os.path.abspath(__file__))
# images folder in dono jagah dhoondhta hai: telegram-security-bot/images aur repo-root/images
_IMAGE_DIRS = [
    _os.path.join(_os.path.dirname(_HERE), "images"),
    _os.path.join(_os.path.dirname(_os.path.dirname(_HERE)), "images"),
    _os.path.join(_os.getcwd(), "images"),
]
_file_id_cache = {}  # image naam -> Telegram file_id (ek baar upload ke baad turant bhejne ke liye)
 
 
def _find_local_image(name):
    for d in _IMAGE_DIRS:
        path = _os.path.join(d, name)
        if _os.path.isfile(path):
            return path
    return None
 
 
async def send_photo_or_text(context, chat_id, image_url, text, reply_to=None, parse_mode=None, reply_markup=None):
    """Photo + caption bhejta hai. Order: cached file_id -> local file upload -> URL -> sirf text.
    Har fail ka asli reason log mein dikhta hai (Render logs)."""
    if image_url:
        name = _os.path.basename(image_url.split("?")[0])
        caption = text[:1024]  # Telegram caption limit
 
        file_id = _file_id_cache.get(name)
        if file_id:
            try:
                await context.bot.send_photo(chat_id, photo=file_id, caption=caption, reply_to_message_id=reply_to, parse_mode=parse_mode, reply_markup=reply_markup)
                return
            except Exception as e:
                logger.warning("send_photo (file_id) failed for %s: %s", name, e)
                _file_id_cache.pop(name, None)
 
        local = _find_local_image(name)
        if local:
            try:
                with open(local, "rb") as f:
                    msg = await context.bot.send_photo(chat_id, photo=f, caption=caption, reply_to_message_id=reply_to, parse_mode=parse_mode, reply_markup=reply_markup)
                if msg and msg.photo:
                    _file_id_cache[name] = msg.photo[-1].file_id
                return
            except Exception as e:
                logger.warning("send_photo (local file %s) failed: %s", local, e)
        else:
            logger.warning("Local image '%s' nahi mili. Dhoondhe: %s", name, _IMAGE_DIRS)
 
        try:
            await context.bot.send_photo(chat_id, photo=image_url, caption=caption, reply_to_message_id=reply_to, parse_mode=parse_mode, reply_markup=reply_markup)
            return
        except Exception as e:
            logger.warning("send_photo (URL %s) failed: %s", image_url, e)
 
    await context.bot.send_message(chat_id, text, reply_to_message_id=reply_to, parse_mode=parse_mode, reply_markup=reply_markup)
 
 
 
async def is_owner(chat_id: int, user_id: int, context: ContextTypes.DEFAULT_TYPE = None) -> bool:
    group = db.get_group(chat_id)
    if group["owner_id"] == user_id:
        return True
 
    # FIX: DB mein owner_id set nahi (ya galat) hai to Telegram se asli
    # group creator verify karo, aur sahi hone par DB mein save kar lo.
    if context is not None:
        try:
            member = await context.bot.get_chat_member(chat_id, user_id)
            if member.status == "creator":
                db.update_group(chat_id, owner_id=user_id)
                return True
        except Exception:
            pass
    return False
 
 
async def is_authorized_admin(chat_id: int, user_id: int, permission: str = None, context: ContextTypes.DEFAULT_TYPE = None) -> bool:
    """
    Owner ya bot ke through authorized admin check karta hai.
    Agar 'permission' None hai (yaani sirf general exemption chahiye, jaise
    moderation/force-join se bachna), to Telegram ke real admins/owner bhi
    automatically authorized maane jaate hain — chahe unhe /addadmin se add
    kiya ho ya sirf Telegram ke group settings se admin banaya ho.
    Specific permissions (can_ban, can_mute, can_warn, can_settings) ke liye
    sirf owner ya bot ke /addadmin se di gayi permission hi count hoti hai.
    """
    if await is_owner(chat_id, user_id, context):
        return True
 
    record = db.get_group_admin(chat_id, user_id)
    if record:
        if permission is None:
            return True
        if record.get(permission, 0):
            return True
 
    if context is not None:
        try:
            member = await context.bot.get_chat_member(chat_id, user_id)
            if member.status in ("administrator", "creator"):
                return True
        except Exception:
            pass
 
    return False
 
 
async def _require_mention(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """
    Group mein kai bots ho sakte hain jinke paas same-naam commands (/ban, /mute wagairah)
    hote hain. Bina @mention ke Telegram sab bots ko trigger kar deta hai, isliye
    admin commands ke liye bot ka @username mention karna zaroori hai.
    True = mention sahi hai (ya private chat hai). False = mention missing, already reply bhej diya.
    """
    chat = update.effective_chat
    if chat.type == "private":
        return True
    bot_username = (context.bot.username or "").lower()
    text = (update.message.text or "") if update.message else ""
    if bot_username and f"@{bot_username}" not in text.lower():
        await update.message.reply_text(
            f"ℹ️ Please mention me to use this command — e.g. `/ban@{context.bot.username}`.",
            parse_mode="Markdown",
        )
        return False
    return True
 
 
async def guard_or_warn(update: Update, context: ContextTypes.DEFAULT_TYPE, permission: str = None) -> bool:
    """True return karta hai agar user authorized hai. Warna warning bhej kar False return karta hai."""
    chat = update.effective_chat
    user = update.effective_user
 
    if not await _require_mention(update, context):
        return False
 
    if await is_authorized_admin(chat.id, user.id, permission, context=context):
        return True
 
    lang = db.get_group(chat.id)["default_language"]
    await update.message.reply_text(t(lang, "unauthorized_command"))
    await send_log(context, chat.id, t(lang, "log_unauthorized_cmd", name=user.full_name))
    return False
 
 
async def owner_guard_or_warn(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """
    guard_or_warn jaisa hi, lekin ADMINS ko bhi allow nahi karta — sirf group
    ka OWNER hi True paata hai. /setchannel, /setgroup jaise sensitive
    commands ke liye use hota hai.
    """
    chat = update.effective_chat
    user = update.effective_user
 
    if not await _require_mention(update, context):
        return False
 
    if await is_owner(chat.id, user.id, context):
        return True
 
    lang = db.get_group(chat.id)["default_language"]
    await update.message.reply_text("🚫 Only the group owner can use this command.")
    await send_log(context, chat.id, t(lang, "log_unauthorized_cmd", name=user.full_name))
    return False
 
 
# ---------- Commands ----------
 
async def add_admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not await owner_guard_or_warn(update, context):
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("↩️ Reply to a user's message to use this command.")
        return
 
    target = update.message.reply_to_message.from_user
    db.add_group_admin(chat.id, target.id)
    lang = db.get_group(chat.id)["default_language"]
    await update.message.reply_text(t(lang, "admin_added", name=target.full_name))
    await send_log(context, chat.id, t(lang, "log_admin_action", name=target.full_name, action="added as admin"))
 
 
async def remove_admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not await owner_guard_or_warn(update, context):
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("↩️ Reply to a user's message to use this command.")
        return
 
    target = update.message.reply_to_message.from_user
    db.remove_group_admin(chat.id, target.id)
    lang = db.get_group(chat.id)["default_language"]
    await update.message.reply_text(t(lang, "admin_removed", name=target.full_name))
    await send_log(context, chat.id, t(lang, "log_admin_action", name=target.full_name, action="removed as admin"))
 
 
async def _resolve_target(update: Update, context: ContextTypes.DEFAULT_TYPE, usage: str):
    """
    Target user nikalta hai: kisi message par reply karke, ya seedha user ID likhkar.
    Return: (user_id, name, baaki_args). Target na mile to usage hint bhejta hai
    aur (None, None, []) return karta hai.
    """
    msg = update.message
    if msg.reply_to_message and msg.reply_to_message.from_user:
        u = msg.reply_to_message.from_user
        return u.id, u.full_name, list(context.args)
    if context.args and context.args[0].lstrip("-").isdigit():
        uid = int(context.args[0])
        return uid, str(uid), list(context.args[1:])
    await msg.reply_text(usage)
    return None, None, []
 
 
async def _is_protected(update: Update, context: ContextTypes.DEFAULT_TYPE, target_id: int) -> bool:
    """Bot khud, owner ya admins par ban/mute nahi chalta. True = roko."""
    chat = update.effective_chat
    if target_id == context.bot.id:
        await update.message.reply_text("⚠️ I can't do that to myself.")
        return True
    if target_id == update.effective_user.id:
        await update.message.reply_text("⚠️ You can't do that to yourself.")
        return True
    if await is_authorized_admin(chat.id, target_id, context=context):
        await update.message.reply_text("⚠️ I can't ban/mute the group owner or an admin.")
        return True
    return False
 
 
async def ban_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not await guard_or_warn(update, context, "can_ban"):
        return
    target_id, target_name, _ = await _resolve_target(
        update, context, "↩️ Reply to a user's message with /ban, or use /ban <user_id>."
    )
    if target_id is None or await _is_protected(update, context, target_id):
        return
 
    try:
        await chat.ban_member(target_id)
    except Exception as e:
        await update.message.reply_text(f"⚠️ Ban failed: {e}\nMake sure I'm an admin with the 'Ban users' right.")
        return
 
    db.incr_stat("bans")
    lang = db.get_group(chat.id)["default_language"]
    await send_photo_or_text(
        context, chat.id, BANNED_IMAGE,
        t(lang, "user_blocked", name=target_name),
        reply_to=update.message.message_id,
    )
    await send_log(context, chat.id, t(lang, "log_block", name=target_name))
 
 
async def unban_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not await guard_or_warn(update, context, "can_ban"):
        return
    target_id, target_name, _ = await _resolve_target(
        update, context, "↩️ Reply to the banned user's message with /unban, or use /unban <user_id>."
    )
    if target_id is None:
        return
 
    try:
        await chat.unban_member(target_id, only_if_banned=True)
    except Exception as e:
        await update.message.reply_text(f"⚠️ Unban failed: {e}\nMake sure I'm an admin with the 'Ban users' right.")
        return
 
    db.unblock_user(chat.id, target_id)
    lang = db.get_group(chat.id)["default_language"]
    await send_photo_or_text(
        context, chat.id, UNBANNED_IMAGE,
        t(lang, "user_unblocked", name=target_name),
        reply_to=update.message.message_id,
    )
    await send_log(context, chat.id, t(lang, "log_admin_action", name=target_name, action="unbanned"))
 
 
async def mute_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/mute [minutes] — reply karke ya /mute <user_id> [minutes]. Minutes na do to group ki default mute duration."""
    chat = update.effective_chat
    if not await guard_or_warn(update, context, "can_mute"):
        return
    target_id, target_name, rest = await _resolve_target(
        update, context, "↩️ Reply to a user's message with /mute [minutes], or use /mute <user_id> [minutes]."
    )
    if target_id is None or await _is_protected(update, context, target_id):
        return
 
    group = db.get_group(chat.id)
    seconds = group["mute_duration"]
    if rest and rest[0].isdigit() and int(rest[0]) > 0:
        seconds = int(rest[0]) * 60
    until = int(time.time()) + seconds
 
    try:
        await chat.restrict_member(target_id, ChatPermissions(can_send_messages=False), until_date=until)
    except Exception as e:
        await update.message.reply_text(f"⚠️ Mute failed: {e}\nMake sure I'm an admin with the 'Restrict members' right.")
        return
 
    minutes = max(1, seconds // 60)
    await update.message.reply_text(f"🔇 {target_name} has been muted for {minutes} minute(s). Use /unmute to undo.")
    lang = group["default_language"]
    await send_log(context, chat.id, t(lang, "log_mute", name=target_name))
 
 
async def unmute_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not await guard_or_warn(update, context, "can_mute"):
        return
    target_id, target_name, _ = await _resolve_target(
        update, context, "↩️ Reply to a muted user's message with /unmute, or use /unmute <user_id>."
    )
    if target_id is None:
        return
 
    try:
        group_chat = await context.bot.get_chat(chat.id)
        await chat.restrict_member(target_id, group_chat.permissions)
    except Exception as e:
        await update.message.reply_text(f"⚠️ Unmute failed: {e}\nMake sure I'm an admin with the 'Restrict members' right.")
        return
 
    db.unblock_user(chat.id, target_id)
    await update.message.reply_text(f"🔊 {target_name} has been unmuted.")
 
 
async def delete_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /delete — kisi message par reply karke likho, bot wo message (aur apna command) delete kar dega.
    Sirf owner/admin. Normal user ke liye kuch nahi hota (koi reply bhi nahi).
    """
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not message or not user or chat.type not in ("group", "supergroup"):
        return
    if not await is_authorized_admin(chat.id, user.id, context=context):
        return
 
    target = message.reply_to_message
    if target is None:
        await context.bot.send_message(chat.id, "↩️ Reply to a message with /delete to remove it.")
        return
 
    try:
        await target.delete()
    except Exception:
        logger.warning("delete_command: message delete failed in chat %s (bot ko Delete messages permission chahiye)", chat.id)
    try:
        await message.delete()
    except Exception:
        pass
 
 
async def warn_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not await guard_or_warn(update, context, "can_warn"):
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("↩️ Reply to a user's message with /warn [reason].")
        return
    target = update.message.reply_to_message.from_user
    reason = " ".join(context.args) if context.args else "manual warning"
    await _issue_warning(update, context, target, reason, warned_by=update.effective_user)
 
 
def _user_link(user_id, name):
    """Clickable naam (tap karne par profile khulti hai)."""
    return f'<a href="tg://user?id={user_id}">{html.escape(name or "User")}</a>'
 
 
def _warned_by_html(context, warned_by):
    """
    'Warned by' ka naam. Jisne warning di uska naam (admin/owner ya doosra user).
    Auto warning (bad word, link) mein warned_by None hota hai -> is bot ka naam.
    """
    if warned_by is not None and getattr(warned_by, "id", None):
        return _user_link(warned_by.id, warned_by.full_name)
    name = html.escape(getattr(context.bot, "first_name", None) or "Security Bot")
    username = getattr(context.bot, "username", None)
    if username:
        return f'<a href="https://t.me/{html.escape(username)}">{name}</a>'
    return name
 
 
def _warning_text(context, target, warned_by, reason, count, limit):
    """Warning ka stylish text (HTML). Reason me jo asli reason hai wahi aata hai."""
    return (
        "⚠️ <b>Member Warned</b>\n\n"
        f"👤 <b>Name:</b> {_user_link(target.id, target.full_name)}\n"
        f"🛡 <b>Warned by:</b> {_warned_by_html(context, warned_by)}\n"
        f"📝 <b>Reason:</b> {html.escape(str(reason))}\n"
        f"🌐 <b>Strikes:</b> <code>[{count}/{limit}]</code>\n\n"
        f"<blockquote>Reaching {limit} warnings will get you restricted.</blockquote>"
    )
 
 
def _warning_bar(count, limit):
    """🟥🟥🟥⬜⬜ 3/5"""
    count = max(0, min(count, limit))
    return "🟥" * count + "⬜" * (limit - count) + f" {count}/{limit}"


def _warning_keyboard(target_id, count, limit):
    """Warning ke neeche 2 buttons: [🗑 Remove] [🟥🟥🟥⬜⬜ 3/5]"""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🗑 Remove", callback_data=f"rmwarn:{target_id}"),
        InlineKeyboardButton(_warning_bar(count, limit), callback_data=f"wstat:{target_id}"),
    ]])


async def warning_status_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Progress bar wale button par popup: kitni warnings hain."""
    query = update.callback_query
    chat = query.message.chat if query.message else None
    try:
        target_id = int(query.data.split(":", 1)[1])
    except Exception:
        await query.answer()
        return
    count = db.get_warning_count(chat.id, target_id) if chat else 0
    await query.answer(f"{count} of {DEFAULT_WARNING_LIMIT} warnings used.", show_alert=False)


async def remove_warning_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """🗑 Remove button: sirf owner/admins. Har dabane par ek warning kam."""
    query = update.callback_query
    message = query.message
    if message is None:
        await query.answer()
        return
    chat = message.chat
    user = query.from_user
    limit = DEFAULT_WARNING_LIMIT

    if not await is_authorized_admin(chat.id, user.id, context=context):
        await query.answer("Only admins can remove warnings.", show_alert=True)
        return

    try:
        target_id = int(query.data.split(":", 1)[1])
    except Exception:
        await query.answer()
        return

    new_count = db.remove_warning(chat.id, target_id)
    if new_count is None:
        await query.answer("No warnings left for this user.", show_alert=True)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    # Message ka purana HTML lekar sirf Strikes + last line badlo
    is_photo = bool(message.photo)
    old_html = (message.caption_html if is_photo else message.text_html) or ""
    new_html = re.sub(r"\n\n(?:♻️|✅) .*\Z", "", old_html, flags=re.S)
    new_html = re.sub(r"<code>\[\d+/\d+\]</code>", f"<code>[{new_count}/{limit}]</code>", new_html, count=1)
    by_link = _user_link(user.id, user.full_name)
    if new_count == 0:
        new_html += f"\n\n✅ All warnings removed by {by_link}"
        markup = None
    else:
        new_html += f"\n\n♻️ Warning removed by {by_link}"
        markup = _warning_keyboard(target_id, new_count, limit)

    try:
        if is_photo:
            await query.edit_message_caption(caption=new_html, parse_mode=ParseMode.HTML, reply_markup=markup)
        else:
            await query.edit_message_text(new_html, parse_mode=ParseMode.HTML, reply_markup=markup)
    except Exception as e:
        if "not modified" not in str(e).lower():
            logger.warning("remove_warning edit failed in chat %s: %s", chat.id, e)

    await query.answer(f"Warning removed ✅ ({new_count}/{limit})")

    try:
        tm = await context.bot.get_chat_member(chat.id, target_id)
        tname = tm.user.full_name
    except Exception:
        tname = f"user {target_id}"
    await send_log(context, chat.id, f"♻️ Warning removed from {tname} by {user.full_name} ({new_count}/{limit})")


async def _issue_warning(update: Update, context: ContextTypes.DEFAULT_TYPE, target, reason, warned_by=None):
    """
    Central warning function — moderation.py bhi ise use karta hai.
    NOTE: update.message.reply_text() use nahi karte, kyunki bad-word/spam
    flow mein message pehle hi delete ho chuka hota hai — usko reply karne
    ki koshish Telegram error deti hai aur function beech mein ruk jata hai
    (isliye restriction wala part kabhi chalta nahi tha). Isliye seedha
    context.bot.send_message() use karte hain.
    """
    chat = update.effective_chat
    group = db.get_group(chat.id)
    lang = db.get_effective_language(chat.id, target.id)  # target user ki apni language
    count = db.add_warning(chat.id, target.id)
    db.incr_stat("warnings")
    limit = DEFAULT_WARNING_LIMIT  # config.py se (DB ki purani value ignore)
 
    # Limit poori hone par user restrict ho jata hai (count 0) -> us message par buttons nahi
    markup = _warning_keyboard(target.id, count, limit) if count < limit else None
    try:
        await send_photo_or_text(
            context, chat.id, WARNING_IMAGE,
            _warning_text(context, target, warned_by, reason, count, limit),
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )
    except Exception:
        # HTML me koi dikkat aayi to purana simple text bhej do, warning kabhi miss nahi hogi
        logger.exception("stylish warning text failed, falling back to plain text")
        await send_photo_or_text(
            context, chat.id, WARNING_IMAGE,
            t(lang, "warning_issued", name=target.full_name, count=count, limit=limit, reason=reason),
            reply_markup=markup,
        )
    await send_log(context, chat.id, t(lang, "log_warning", name=target.full_name, count=count, limit=limit, reason=reason))
 
    if count >= limit:
        # Pehli baar limit poori: sirf 3 din restrict. Doosri baar: permanent restrict.
        past = db.get_restrict_count(chat.id, target.id)
        if past >= 1:
            try:
                # until_date nahi => hamesha ke liye restrict
                await chat.restrict_member(target.id, ChatPermissions(can_send_messages=False))
            except Exception:
                pass
            db.block_user(chat.id, target.id, 10 * 365 * 24 * 60 * 60)
            msg = f"🚫 {target.full_name} reached the warning limit again and has been permanently restricted."
        else:
            seconds = LINK_SPAM_RESTRICT_DAYS * 24 * 60 * 60
            try:
                await chat.restrict_member(
                    target.id,
                    ChatPermissions(can_send_messages=False),
                    until_date=int(time.time()) + seconds,
                )
            except Exception:
                pass
            db.block_user(chat.id, target.id, seconds)
            msg = (
                f"🚫 {target.full_name} reached the warning limit and is restricted for "
                f"{LINK_SPAM_RESTRICT_DAYS} days. Next time it will be permanent."
            )
        db.add_restrict_count(chat.id, target.id)
        db.reset_warnings(chat.id, target.id)
        await context.bot.send_message(chat.id, msg)
        await send_log(context, chat.id, t(lang, "log_mute", name=target.full_name))
 
 
 
 
 
 
 
 
 
 
