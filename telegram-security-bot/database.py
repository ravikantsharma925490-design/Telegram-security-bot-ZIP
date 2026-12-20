"""
Database module — MongoDB (pymongo) ka use karke har group ki config, users ki
language, warnings, admins wagairah save karta hai. Har group ki config alag rehti hai.
 
Function names purane (SQLite version) jaise hi rakhe gaye hain, taaki handlers/*.py
mein kuch badalne ki zaroorat na pade.
"""
 
import time
from pymongo import MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError
 
from config import MONGO_URI, MONGO_DB_NAME, DEFAULT_WARNING_LIMIT, DEFAULT_MUTE_DURATION, DEFAULT_BLOCK_DURATION, DEFAULT_REQUIRED_CHANNEL, DEFAULT_REQUIRED_GROUP
 
_client = None
_db = None
 
DEFAULT_GROUP = {
    "owner_id": None,
    "default_language": "en",
    "anti_spam": 1,
    "flood_protection": 1,
    "bad_word_filter": 1,
    "media_protection": 1,
    "suspicious_activity": 1,
    "force_join": 1,
    "required_channel": DEFAULT_REQUIRED_CHANNEL,
    "required_group": DEFAULT_REQUIRED_GROUP,
    "warning_limit": DEFAULT_WARNING_LIMIT,
    "mute_duration": DEFAULT_MUTE_DURATION,
    "block_duration": DEFAULT_BLOCK_DURATION,
    "unauthorized_cmd_protection": 1,
    "admin_alerts": 1,
    "log_chat_id": 0,
    "auto_accept_requests": 1,
    "block_bot_add": 0,
    # Daily Tag ke 5 slot: shuru mein sab OFF. Owner/admin /settings se khud ON karta hai.
    "daily_tag": 0,
    "tag_time": "06:00",
    "daily_tag_afternoon": 0,
    "tag_time_afternoon": "12:00",
    "daily_tag_evening": 0,
    "tag_time_evening": "18:00",
    "daily_tag_night": 0,
    "tag_time_night": "22:00",
    "daily_tag_midnight": 0,
    "tag_time_midnight": "00:00",
    "setup_done": 0,
}
 
 
def init_db():
    """MongoDB connect karta hai aur zaroori indexes bana deta hai."""
    global _client, _db
    _client = MongoClient(MONGO_URI)
    _db = _client[MONGO_DB_NAME]
 
    _db.groups.create_index("chat_id", unique=True)
    _db.group_admins.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    _db.user_prefs.create_index("user_id", unique=True)
    _db.warnings.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    _db.blocked_users.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    _db.flood.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    _db.restrict_history.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    _db.bio_checks.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    _db.group_bots.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    _db.group_bots.create_index([("chat_id", 1), ("username", 1)])
    _db.group_users.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    _db.group_users.create_index([("chat_id", 1), ("username", 1)])
    _db.bot_users.create_index("user_id", unique=True)

    _migrate_daily_tag_default_off()


DAILY_TAG_ON_FIELDS = (
    "daily_tag", "daily_tag_afternoon", "daily_tag_evening", "daily_tag_night", "daily_tag_midnight",
)


def _migrate_daily_tag_default_off():
    """Sirf EK baar: saare purane groups ke 5 Daily Tag slot OFF kar deta hai.
    Marker pehle atomically insert hota hai, isliye ye dobara kabhi nahi chalta
    (admin ne baad mein jo slot ON kiya wo OFF nahi hoga)."""
    try:
        _db.meta.insert_one({"_id": "daily_tag_default_off_v1", "at": time.time()})
    except DuplicateKeyError:
        return  # pehle ho chuka hai
    _db.groups.update_many({}, {"$set": {f: 0 for f in DAILY_TAG_ON_FIELDS}})
 
 
 
# ---------- Flood tracking (MongoDB mein, serverless ke liye) ----------
 
def add_flood_hit(chat_id, user_id, window):
    """Flood count MongoDB mein rakhta hai (serverless mein memory reset ho jati hai)."""
    now = time.time()
    doc = _db.flood.find_one_and_update(
        {"chat_id": chat_id, "user_id": user_id},
        {"$push": {"ts": {"$each": [now], "$slice": -20}}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return sum(1 for ts in doc["ts"] if now - ts < window)
 
 
# ---------- Group ke bots (kaun sa bot kis group mein hai) ----------
 
def add_group_bot(chat_id, user_id, username):
    """Group mein add hue bot ko yaad rakhta hai (username lowercase, bina @ ke)."""
    _db.group_bots.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {"$set": {"username": (username or "").lstrip("@").lower()}},
        upsert=True,
    )
 
 
def remove_group_bot(chat_id, user_id):
    _db.group_bots.delete_one({"chat_id": chat_id, "user_id": user_id})
 
 
def is_group_bot(chat_id, username):
    """True agar ye bot (username se) is group mein yaad hai."""
    return _db.group_bots.find_one(
        {"chat_id": chat_id, "username": (username or "").lstrip("@").lower()}
    ) is not None
 
 
# ---------- Group ke users (join / message / mention par save) ----------
 
_user_cache = {}  # (chat_id, user_id) -> (username, name): same data baar-baar DB mein na likhna pade
 
 
def save_group_user(chat_id, user_id, username, name):
    """User ko group ke liye save/update karta hai (username lowercase, bina @ ke)."""
    username = (username or "").lstrip("@").lower()
    name = name or ""
    key = (chat_id, user_id)
    if _user_cache.get(key) == (username, name):
        return
    _db.group_users.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {"$set": {"username": username, "name": name, "saved_at": time.time()}},
        upsert=True,
    )
    if len(_user_cache) > 50000:
        _user_cache.clear()
    _user_cache[key] = (username, name)
 
 
def remove_group_user(chat_id, user_id):
    """User group chhode ya ban ho to uska data hata deta hai."""
    _user_cache.pop((chat_id, user_id), None)
    _db.group_users.delete_one({"chat_id": chat_id, "user_id": user_id})
 
 
def is_saved_user(chat_id, user_id):
    return _db.group_users.find_one({"chat_id": chat_id, "user_id": user_id}) is not None
 
 
def get_saved_user_by_username(chat_id, username):
    return _db.group_users.find_one(
        {"chat_id": chat_id, "username": (username or "").lstrip("@").lower()}
    )
 
 
# ---------- Bot ke private users (jinhone bot ko /start ya message kiya) ----------
 
_bot_user_cache = {}  # user_id -> (username, name)
 
 
def save_bot_user(user_id, username, name):
    username = (username or "").lstrip("@").lower()
    name = name or ""
    if _bot_user_cache.get(user_id) == (username, name):
        return False
    res = _db.bot_users.update_one(
        {"user_id": user_id},
        {"$set": {"username": username, "name": name}, "$setOnInsert": {"started_at": time.time()}},
        upsert=True,
    )
    if len(_bot_user_cache) > 50000:
        _bot_user_cache.clear()
    _bot_user_cache[user_id] = (username, name)
    return res.upserted_id is not None  # True = bilkul naya user (pehli baar)
 
 
def remove_bot_user(user_id):
    """User ne bot block kar diya => list se hata do."""
    _bot_user_cache.pop(user_id, None)
    _db.bot_users.delete_one({"user_id": user_id})
 
 
def count_bot_users():
    """Bot ke total users (jinhone bot ko private mein start/message kiya)."""
    return _db.bot_users.count_documents({})
 
 
def list_bot_user_ids():
    return [d["user_id"] for d in _db.bot_users.find({}, {"user_id": 1})]
 
 
# ---------- Join DM (ek user ko ek group ke liye ek hi baar) ----------
 
def claim_join_dm(chat_id, user_id):
    """True = pehli baar (DM bhej sakte ho). False = pehle ja chuka / koi aur abhi bhej raha hai."""
    from pymongo.errors import DuplicateKeyError
    try:
        _db.join_dms.insert_one({"_id": f"{chat_id}:{user_id}", "ts": time.time()})
        return True
    except DuplicateKeyError:
        return False
 
 
def release_join_dm(chat_id, user_id):
    """DM fail hua to claim wapas, taaki baad mein dobara try ho sake."""
    try:
        _db.join_dms.delete_one({"_id": f"{chat_id}:{user_id}"})
    except Exception:
        pass
 
 
# ---------- Broadcast job (ek time par ek) ----------
 
def save_broadcast_job(job):
    _db.broadcast_job.replace_one({"_id": "current"}, job, upsert=True)
 
 
def get_broadcast_job():
    return _db.broadcast_job.find_one({"_id": "current"})
 
 
def update_broadcast_job(**fields):
    _db.broadcast_job.update_one({"_id": "current"}, {"$set": fields})
 
 
def delete_broadcast_job():
    _db.broadcast_job.delete_one({"_id": "current"})
 
 
def claim_broadcast_job(statuses, lock_seconds):
    """Job ko atomically 'running' + lock karta hai (double-tap par do baar nahi chalega). None = nahi mila/locked."""
    now = time.time()
    return _db.broadcast_job.find_one_and_update(
        {
            "_id": "current",
            "status": {"$in": statuses},
            "$or": [{"locked_until": {"$exists": False}}, {"locked_until": {"$lt": now}}],
        },
        {"$set": {"status": "running", "locked_until": now + lock_seconds}},
        return_document=ReturnDocument.AFTER,
    )
 
 
# ---------- Daily Tag (roz subah sabko tag) ----------
 
def list_group_users_after(chat_id, last_user_id, limit):
    """Is group ke saved users, user_id ke order mein, last_user_id ke baad se (agla batch)."""
    return list(
        _db.group_users.find({"chat_id": chat_id, "user_id": {"$gt": last_user_id}})
        .sort("user_id", 1)
        .limit(limit)
    )
 
 
def list_daily_tag_groups():
    """Saare real groups (Daily Tag ke ON/OFF, time aur 'kab ON kiya' ke fields ke saath). Slot ON hai ya nahi, ye
    daily_tag.py dekhta hai (field na ho to OFF maana jata hai)."""
    proj = {"chat_id": 1, "daily_tag": 1, "tag_time": 1, "tag_on_at_morning": 1}
    for slot in ("afternoon", "evening", "night", "midnight"):
        proj[f"daily_tag_{slot}"] = 1
        proj[f"tag_time_{slot}"] = 1
        proj[f"tag_on_at_{slot}"] = 1
    return list(_db.groups.find({"chat_id": {"$lt": 0}}, proj))
 
 
def get_tag_states(state_ids):
    """state_ids: 'chat_id:slot' strings (aur purani state ke liye sirf chat_id int)."""
    if not state_ids:
        return {}
    return {d["_id"]: d for d in _db.daily_tag_state.find({"_id": {"$in": list(state_ids)}})}
 
 
def reset_tag_states():
    """Test ke liye: saari Daily Tag state hata deta hai, taaki dobara tag chal sake."""
    return _db.daily_tag_state.delete_many({}).deleted_count
 
 
def claim_tag_state(state_id, slot_date, lock_seconds):
    """Ek group ke ek slot ke aaj ke tag ko atomically 'running' + lock karta hai.
    None = done / locked / abhi wait karna hai."""
    now = time.time()
    # Naya din / naya slot-date: state nayi shuru karo (purani date ki state ho to)
    _db.daily_tag_state.update_one(
        {"_id": state_id, "date": {"$ne": slot_date}},
        {"$set": {"date": slot_date, "status": "running", "last_id": 0, "sent_msgs": 0, "tagged": 0,
                  "locked_until": 0, "next_try": 0}},
        upsert=False,
    )
    try:
        _db.daily_tag_state.insert_one(
            {"_id": state_id, "date": slot_date, "status": "running", "last_id": 0, "sent_msgs": 0,
             "tagged": 0, "locked_until": 0, "next_try": 0}
        )
    except Exception:
        pass  # pehle se hai
    return _db.daily_tag_state.find_one_and_update(
        {
            "_id": state_id,
            "date": slot_date,
            "status": "running",
            "locked_until": {"$lt": now},
            "next_try": {"$lt": now},
        },
        {"$set": {"locked_until": now + lock_seconds}},
        return_document=ReturnDocument.AFTER,
    )
 
 
def save_tag_progress(state_id, **fields):
    _db.daily_tag_state.update_one({"_id": state_id}, {"$set": fields})
 
 
def finish_tag_run(state_id, slot_date, last_id, sent_msgs, tagged, finished, next_try):
    fields = {"last_id": last_id, "sent_msgs": sent_msgs, "tagged": tagged,
              "locked_until": 0, "next_try": next_try}
    if finished:
        fields["status"] = "done"
    _db.daily_tag_state.update_one({"_id": state_id, "date": slot_date}, {"$set": fields})
 
 
# ---------- Bio-link check state ----------
 
def get_bio_state(chat_id, user_id):
    """Is user ki bio kab check hui aur notice ja chuka hai ya nahi."""
    return _db.bio_checks.find_one({"chat_id": chat_id, "user_id": user_id})
 
 
def set_bio_state(chat_id, user_id, notified_now=False):
    """checked_at hamesha taza hota hai; notified_at tabhi badalta hai jab notice bheja gaya."""
    fields = {"checked_at": time.time()}
    if notified_now:
        fields["notified_at"] = time.time()
    _db.bio_checks.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {"$set": fields},
        upsert=True,
    )
 
 
# ---------- Group config helpers ----------
 
def get_group(chat_id):
    doc = _db.groups.find_one({"chat_id": chat_id})
    if doc is None:
        doc = {"chat_id": chat_id, **DEFAULT_GROUP}
        _db.groups.insert_one(doc)
    return doc
 
 
def update_group(chat_id, **kwargs):
    get_group(chat_id)  # ensure doc exists
    _db.groups.update_one({"chat_id": chat_id}, {"$set": kwargs})
 
 
def toggle_group_setting(chat_id, field):
    group = get_group(chat_id)
    new_val = 0 if group.get(field, DEFAULT_GROUP.get(field, 0)) else 1
    update_group(chat_id, **{field: new_val})
    return new_val
 
 
# ---------- Admin helpers ----------
 
def add_group_admin(chat_id, user_id, can_ban=1, can_mute=1, can_warn=1, can_settings=0):
    _db.group_admins.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {"$set": {
            "can_ban": can_ban, "can_mute": can_mute,
            "can_warn": can_warn, "can_settings": can_settings,
        }},
        upsert=True,
    )
 
 
def remove_group_admin(chat_id, user_id):
    _db.group_admins.delete_one({"chat_id": chat_id, "user_id": user_id})
 
 
def get_group_admin(chat_id, user_id):
    return _db.group_admins.find_one({"chat_id": chat_id, "user_id": user_id})
 
 
# ---------- Language helpers ----------
 
def get_user_language(user_id):
    doc = _db.user_prefs.find_one({"user_id": user_id})
    return doc["language"] if doc else "en"
 
 
def has_user_language(user_id):
    """True agar is user ne khud apni language choose ki hai (welcome button se)."""
    return _db.user_prefs.find_one({"user_id": user_id}) is not None
 
 
def get_effective_language(chat_id, user_id):
    """
    User ne agar khud apni language choose ki hai to wahi return karta hai,
    warna group ki default language.
    """
    if has_user_language(user_id):
        return get_user_language(user_id)
    return get_group(chat_id)["default_language"]
 
 
def set_user_language(user_id, lang_code):
    _db.user_prefs.update_one(
        {"user_id": user_id}, {"$set": {"language": lang_code}}, upsert=True
    )
 
 
# ---------- Warning helpers ----------
 
def add_warning(chat_id, user_id):
    _db.warnings.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {"$inc": {"count": 1}},
        upsert=True,
    )
    doc = _db.warnings.find_one({"chat_id": chat_id, "user_id": user_id})
    return doc["count"]
 
 
def get_warning_count(chat_id, user_id):
    doc = _db.warnings.find_one({"chat_id": chat_id, "user_id": user_id})
    return doc["count"] if doc else 0


def remove_warning(chat_id, user_id):
    """Ek warning kam karta hai. Naya count return karta hai; warning hi nahi bachi to None."""
    doc = _db.warnings.find_one_and_update(
        {"chat_id": chat_id, "user_id": user_id, "count": {"$gt": 0}},
        {"$inc": {"count": -1}},
        return_document=True,  # pymongo ReturnDocument.AFTER
    )
    return doc["count"] if doc else None


def reset_warnings(chat_id, user_id):
    _db.warnings.delete_one({"chat_id": chat_id, "user_id": user_id})
 
 
# ---------- Restrict history (kitni baar warning limit se restrict hua) ----------
 
def get_restrict_count(chat_id, user_id):
    doc = _db.restrict_history.find_one({"chat_id": chat_id, "user_id": user_id})
    return doc["count"] if doc else 0
 
 
def add_restrict_count(chat_id, user_id):
    _db.restrict_history.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {"$inc": {"count": 1}},
        upsert=True,
    )
 
 
# ---------- Block helpers ----------
 
def block_user(chat_id, user_id, duration_seconds):
    until = int(time.time()) + duration_seconds
    _db.blocked_users.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {"$set": {"until": until}},
        upsert=True,
    )
 
 
def unblock_user(chat_id, user_id):
    _db.blocked_users.delete_one({"chat_id": chat_id, "user_id": user_id})
 
 
def is_blocked(chat_id, user_id):
    doc = _db.blocked_users.find_one({"chat_id": chat_id, "user_id": user_id})
    if not doc:
        return False
    if doc["until"] < int(time.time()):
        _db.blocked_users.delete_one({"chat_id": chat_id, "user_id": user_id})
        return False
    return True
 
 
# ---------- Owner stats helpers ----------
 
def incr_stat(name, amount=1):
    """Global counter badhata hai (spam_deleted, bans, warnings)."""
    _db.stats.update_one({"name": name}, {"$inc": {"value": amount}}, upsert=True)
 
 
def _get_stat(name):
    doc = _db.stats.find_one({"name": name})
    return doc["value"] if doc else 0
 
 
def list_group_ids():
    """Sirf real groups/supergroups (Telegram me inki chat id negative hoti hai)."""
    return [d["chat_id"] for d in _db.groups.find({"chat_id": {"$lt": 0}}, {"chat_id": 1})]
 
 
def get_stats():
    return {
        "groups": _db.groups.count_documents({"chat_id": {"$lt": 0}}),
        "groups_setup": _db.groups.count_documents({"chat_id": {"$lt": 0}, "setup_done": 1}),
        "users": _db.user_prefs.count_documents({}),
        "spam_deleted": _get_stat("spam_deleted"),
        "bans": _get_stat("bans"),
        "warnings": _get_stat("warnings"),
    }
 
 
 
 
 
 
 
 
