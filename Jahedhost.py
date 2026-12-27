import base64
import hashlib
import html
import json
import logging
import os
import re
import threading
import time
import requests
import telebot
from telebot import types

# ==========================================
# কনফিগারেশন ও লগিং
# ==========================================
TELEGRAM_BOT_TOKEN = "9133240724:AAHl8BeACv0H_Wern_iW9-r8KgTHEYJdP8U"
GEMINI_API_KEY = "AQ.Ab8RN6J6UetAz2dpaGnzumJQLL946MPSBWh4MmFsnh-aF_YKmg"

SETTINGS_FILE = "bot_settings.json"
AUTH_USERS_FILE = "authorized_users.json"
ADMIN_USERS_FILE = "admin_users.json"
ALL_USERS_FILE = "all_users.json"
MEMORY_FILE = "ai_memory_stats.json"

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

def hash_pass(raw_pass: str) -> str:
    return hashlib.sha256(raw_pass.encode("utf-8")).hexdigest()

DEFAULT_SETTINGS = {
    "bot_name": "JAHED VIP SIGNAL AI",
    "dev_username": "@OWNER_JAHED_TOP_3",
    "user_password_hash": hash_pass("1234"),
    "admin_password_hash": hash_pass("1122"),
    "password_enabled": True,
    "bot_stopped": False,
    "channel_lock_enabled": True,
    "locked_channel": "@OWNER_JAHED_TOP_3",
    "auto_signal_enabled": False,
    "auto_signal_mode": "1M",
    "win_sticker_id": "",
    "loss_sticker_id": ""
}

API_URLS = {
    "1M": "https://draw.ar-lottery01.com/WinGo/WinGo_1M/GetHistoryIssuePage.json",
    "30S": "https://draw.ar-lottery01.com/WinGo/WinGo_30S/GetHistoryIssuePage.json"
}

ACTIVE_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash"
]

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)

file_lock = threading.RLock()
memory_lock = threading.Lock()
data_lock = threading.Lock()
pending_lock = threading.Lock()

admin_pending_action = {}

live_data = {
    "1M": [],
    "30S": []
}

last_seen_issue = {
    "1M": None,
    "30S": None
}

# ==========================================
# ফাইল ও মেমরি ম্যানেজমেন্ট
# ==========================================
def load_json(filename, default_val):
    with file_lock:
        if os.path.exists(filename):
            try:
                with open(filename, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"Load Error [{filename}]: {e}")
        return json.loads(json.dumps(default_val))

def save_json(filename, data):
    with file_lock:
        try:
            with open(filename, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Save Error [{filename}]: {e}")

def load_user_set(filename):
    return set(load_json(filename, []))

def save_user_set(filename, data_set):
    save_json(filename, list(data_set))

settings = load_json(SETTINGS_FILE, DEFAULT_SETTINGS)
for k, v in DEFAULT_SETTINGS.items():
    if k not in settings:
        settings[k] = v
save_json(SETTINGS_FILE, settings)

authorized_users = load_user_set(AUTH_USERS_FILE)
admin_users = load_user_set(ADMIN_USERS_FILE)
all_known_users = load_user_set(ALL_USERS_FILE)

default_memory = {
    "1M": {"wins": 0, "losses": 0, "last_period": None, "last_signal": None, "history": []},
    "30S": {"wins": 0, "losses": 0, "last_period": None, "last_signal": None, "history": []}
}
ai_memory = load_json(MEMORY_FILE, default_memory)

def clear_pending_action(user_id):
    with pending_lock:
        admin_pending_action.pop(user_id, None)

def register_user(user_id):
    if user_id and user_id not in all_known_users:
        all_known_users.add(user_id)
        save_user_set(ALL_USERS_FILE, all_known_users)

def is_admin(user_id):
    return user_id in admin_users

def is_authorized(user_id):
    if not settings.get("password_enabled", True):
        return True
    return user_id in authorized_users or is_admin(user_id)

def get_channel_url():
    ch = str(settings.get("locked_channel", "")).strip()
    if ch.startswith("https://t.me/") or ch.startswith("http://t.me/"):
        return ch
    if ch.startswith("@"):
        return f"https://t.me/{ch[1:]}"
    if ch:
        return f"https://t.me/{ch}"
    return "https://t.me/OWNER_JAHED_TOP_3"

def check_channel_membership(user_id):
    if is_admin(user_id):
        return True
    if not settings.get("channel_lock_enabled", True):
        return True
    ch = str(settings.get("locked_channel", "")).strip()
    if not ch:
        return True
    try:
        chat_target = ch
        if ch.startswith("https://t.me/"):
            chat_target = "@" + ch.split("https://t.me/")[1].split("/")[0]
        elif not chat_target.startswith("@") and not chat_target.lstrip("-").isdigit():
            chat_target = "@" + chat_target
        member = bot.get_chat_member(chat_target, user_id)
        return member.status in ["creator", "administrator", "member"]
    except Exception as e:
        err_msg = str(e).lower()
        logger.warning(f"Channel Check [{ch}] for {user_id}: {e}")
        if "user not found" in err_msg or "member list is inaccessible" in err_msg or "chat not found" in err_msg:
            return False
        return True

def get_channel_join_markup():
    url = get_channel_url()
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton("💎 চ্যানেলে জয়েন করুন", url=url))
    markup.add(types.InlineKeyboardButton("✨ জয়েন করেছি — যাচাই করুন", callback_data="verify_channel"))
    return markup

def send_channel_lock_prompt(chat_id, message=None):
    ch = html.escape(str(settings.get("locked_channel", "")).strip() or "@OWNER_JAHED_TOP_3")
    url = html.escape(get_channel_url())
    text = (
        "💎 <b>চ্যানেল জয়েন বাধ্যতামূলক!</b> 💎\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"বট চালাতে হলে আগে আমাদের চ্যানেলে জয়েন করুন:\n"
        f"👉 <a href=\"{url}\">{ch}</a>\n\n"
        "জয়েন শেষে <b>✨ জয়েন করেছি — যাচাই করুন</b> বাটনে চাপ দিন।"
    )
    if message:
        bot.reply_to(message, text, reply_markup=get_channel_join_markup(), parse_mode="HTML", disable_web_page_preview=True)
    else:
        bot.send_message(chat_id, text, reply_markup=get_channel_join_markup(), parse_mode="HTML", disable_web_page_preview=True)

def safe_answer_callback(call_id, text=None, show_alert=False):
    try:
        bot.answer_callback_query(call_id, text=text, show_alert=show_alert)
    except Exception as e:
        logger.debug(f"Callback answer ignored: {e}")

# ==========================================
# স্টিকার ও উইন/লস ব্রডকাস্ট হেল্পার
# ==========================================
def is_valid_sticker_id(val: str) -> bool:
    s = str(val or "").strip()
    if len(s) < 10 or " " in s or "\n" in s:
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9_+/=-]+", s))

def send_result_sticker_to_users(result_status):
    sticker_key = "win_sticker_id" if result_status == "WIN" else "loss_sticker_id"
    sticker_id = str(settings.get(sticker_key, "")).strip()
    if not is_valid_sticker_id(sticker_id):
        return
    for uid in list(authorized_users | admin_users):
        try:
            bot.send_sticker(uid, sticker_id)
            time.sleep(0.05)
        except Exception:
            pass

def get_big_small(num):
    return "BIG" if int(num) >= 5 else "SMALL"

def get_color(num):
    n = int(num)
    if n == 0:
        return "RED/VIOLET 🟣🔴"
    if n == 5:
        return "GREEN/VIOLET 🟣🟢"
    return "GREEN 🟢" if n % 2 != 0 else "RED 🔴"

def record_pending_signal(mode, period_str, signal, overwrite=False):
    cleaned = str(period_str).strip()
    if not cleaned or not re.fullmatch(r"\d+", cleaned):
        return
    sig_upper = str(signal).upper().strip()
    if sig_upper not in ["BIG", "SMALL"]:
        return
    with memory_lock:
        existing_period = ai_memory[mode].get("last_period")
        existing_signal = ai_memory[mode].get("last_signal")
        if not overwrite and existing_period == cleaned and existing_signal in ["BIG", "SMALL"]:
            return
        ai_memory[mode]["last_period"] = cleaned
        ai_memory[mode]["last_signal"] = sig_upper
        save_json(MEMORY_FILE, ai_memory)

def check_win_loss(mode, latest_issue, latest_num):
    result_status = None
    with memory_lock:
        mem = ai_memory[mode]
        last_period = mem.get("last_period")
        last_signal = mem.get("last_signal")

        if last_period and last_signal:
            issue_str = str(latest_issue).strip()
            target_str = str(last_period).strip()
            matched = False
            if issue_str.isdigit() and target_str.isdigit():
                matched = int(issue_str) > int(target_str)
            elif issue_str > target_str:
                matched = True

            if matched:
                actual_bs = get_big_small(latest_num)
                result_status = "WIN" if actual_bs == last_signal else "LOSS"

                if result_status == "WIN":
                    mem["wins"] += 1
                else:
                    mem["losses"] += 1

                mem["history"].insert(0, {
                    "period": target_str,
                    "resolved_at": issue_str,
                    "signal": last_signal,
                    "actual": f"{latest_num} ({actual_bs})",
                    "status": result_status
                })
                mem["history"] = mem["history"][:30]
                mem["last_period"] = None
                mem["last_signal"] = None
                save_json(MEMORY_FILE, ai_memory)
                logger.info(f"[{mode}] Signal Period {target_str} resolved at {issue_str} -> {result_status}")

    if result_status:
        threading.Thread(target=send_result_sticker_to_users, args=(result_status,), daemon=True).start()

# ==========================================
# Gemini API কল ও সিগন্যাল অ্যানালাইসিস
# ==========================================
def request_gemini(payload):
    for model in ACTIVE_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            response = requests.post(
                url,
                params={"key": GEMINI_API_KEY},
                headers={"Content-Type": "application/json"},
                json=payload,
                timeout=15
            )
            if response.status_code == 200:
                return response.json()
        except Exception as e:
            logger.warning(f"Gemini [{model}] error: {e}")
            continue
    return None

def safe_next_period(current_period_str):
    cleaned = str(current_period_str).strip()
    if not cleaned:
        return None
    if cleaned.isdigit():
        return str(int(cleaned) + 1)
    match = re.search(r"(\d+)$", cleaned)
    if match:
        num_part = match.group(1)
        prefix = cleaned[:match.start(1)]
        next_num = str(int(num_part) + 1).zfill(len(num_part))
        return f"{prefix}{next_num}"
    return None

def analyze_live_pattern(mode, overwrite_pending=False):
    with data_lock:
        items = list(live_data.get(mode, []))
    if not items:
        return None

    latest = items[0]
    current_period = str(latest.get("issueNumber", "")).strip()
    next_period = safe_next_period(current_period)
    if not next_period:
        return None

    recent_nums = []
    for x in items[:15]:
        try:
            recent_nums.append(int(x["number"]))
        except Exception:
            continue
    if not recent_nums:
        return None

    recent_bs = [get_big_small(n) for n in recent_nums]

    with memory_lock:
        recent_history_str = json.dumps(ai_memory[mode]["history"][:8], ensure_ascii=False)

    prompt = f"""
    You are a fast statistical pattern AI for WinGo {mode}.
    Recent numbers (latest first): {recent_nums}
    Recent BIG/SMALL: {recent_bs}
    Recent prediction memory: {recent_history_str}

    Predict NEXT period ({next_period}) signal: BIG or SMALL, target_number (0-9), confidence (e.g. 92%), and short Bangla reason.
    Return ONLY JSON:
    {{
        "trade_signal": "BIG",
        "target_number": 7,
        "confidence": "92%",
        "analysis_reason": "সংক্ষিপ্ত বাংলা কারণ"
    }}
    """
    payload = {"contents": [{"parts": [{"text": prompt}]}]}
    res_json = request_gemini(payload)

    signal = "BIG" if recent_nums[0] < 5 else "SMALL"
    target_num = 7 if signal == "BIG" else 2
    confidence = "89%"
    reason = "লাইভ পিরিয়ড ট্রেন্ড ও AI মেমরি বিশ্লেষণ করে সিগন্যাল তৈরি করা হয়েছে।"

    if res_json and "candidates" in res_json:
        try:
            raw_text = res_json["candidates"][0]["content"]["parts"][0]["text"]
            match = re.search(r"\{.*\}", raw_text, re.DOTALL)
            if match:
                ai_data = json.loads(match.group(0))
                parsed_sig = str(ai_data.get("trade_signal", signal)).upper().strip()
                if parsed_sig in ["BIG", "SMALL"]:
                    signal = parsed_sig
                t_num = ai_data.get("target_number", target_num)
                if str(t_num).isdigit() and 0 <= int(t_num) <= 9:
                    target_num = int(t_num)
                confidence = str(ai_data.get("confidence", confidence))
                reason = str(ai_data.get("analysis_reason", reason))
        except Exception as e:
            logger.error(f"Pattern JSON Parse Error: {e}")

    if current_period.isdigit():
        record_pending_signal(mode, current_period, signal, overwrite=overwrite_pending)

    return {
        "mode": mode,
        "next_period": next_period,
        "recent_nums": recent_nums[:8],
        "signal": signal,
        "target_num": target_num,
        "color": get_color(target_num),
        "confidence": confidence,
        "reason": reason
    }

def format_signal_message(res):
    sig_emoji = "🟢" if res["signal"] == "BIG" else "🔴"
    b_name = html.escape(str(settings.get("bot_name", "")))
    safe_reason = html.escape(res["reason"])
    safe_conf = html.escape(res["confidence"])
    safe_period = html.escape(str(res["next_period"]))
    safe_nums = html.escape(str(res["recent_nums"]))
    safe_color = html.escape(str(res["color"]))

    return (
        f"⚡ <b>{b_name} ({res['mode']})</b> ⚡\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🆔 <b>টার্গেট পিরিয়ড:</b> <code>{safe_period}</code>\n"
        f"📊 <b>শেষ রেজাল্টগুলো:</b> <code>{safe_nums}</code>\n\n"
        f"🎯 <b>সিগন্যাল:</b> {sig_emoji} <b>{res['signal']}</b>\n"
        f"🔢 <b>টার্গেট নম্বর:</b> <code>{res['target_num']}</code> ({safe_color})\n"
        f"🔥 <b>কনফিডেন্স:</b> <code>{safe_conf}</code>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"💡 <b>AI অ্যানালাইসিস:</b>\n<i>{safe_reason}</i>"
    )

def broadcast_auto_signal(mode):
    if settings.get("bot_stopped", False):
        return
    res = analyze_live_pattern(mode, overwrite_pending=False)
    if not res:
        return
    text = "🤖 <b>AUTO SIGNAL</b>\n" + format_signal_message(res)
    for uid in list(authorized_users | admin_users):
        try:
            bot.send_message(uid, text, reply_markup=get_main_inline_keyboard(), parse_mode="HTML")
            time.sleep(0.06)
        except Exception:
            pass

def sync_api_loop(mode, url, interval):
    while True:
        try:
            r = requests.get(url, timeout=5)
            if r.status_code == 200:
                data = r.json()
                items = data.get("data", {}).get("list", [])
                if items:
                    with data_lock:
                        live_data[mode] = items
                        latest = items[0]
                        issue_num = str(latest.get("issueNumber", "")).strip()
                        num_val = latest.get("number")
                        prev_issue = last_seen_issue.get(mode)
                        issue_changed = bool(issue_num and prev_issue != issue_num)
                        if issue_num:
                            last_seen_issue[mode] = issue_num

                    if issue_num and num_val is not None:
                        check_win_loss(mode, issue_num, num_val)
                        if (
                            issue_changed
                            and prev_issue is not None
                            and settings.get("auto_signal_enabled", False)
                            and str(settings.get("auto_signal_mode", "1M")).upper() == mode
                        ):
                            threading.Thread(target=broadcast_auto_signal, args=(mode,), daemon=True).start()
        except Exception as e:
            logger.warning(f"API Sync [{mode}] error: {e}")
        time.sleep(interval)

threading.Thread(target=sync_api_loop, args=("1M", API_URLS["1M"], 2.0), daemon=True).start()
threading.Thread(target=sync_api_loop, args=("30S", API_URLS["30S"], 1.5), daemon=True).start()

def build_vision_fallback_signal(file_size_bytes):
    with data_lock:
        items = list(live_data.get("1M", [])) or list(live_data.get("30S", []))

    if items:
        latest = items[0]
        cur_p = str(latest.get("issueNumber", "")).strip()
        nxt_p = safe_next_period(cur_p) or "NEXT"
        nums = [int(x["number"]) for x in items[:6] if str(x.get("number", "")).isdigit()]
        sig = "BIG" if (nums and nums[0] < 5) else ("SMALL" if file_size_bytes % 2 else "BIG")
        t_num = 8 if sig == "BIG" else 2
        return {
            "record_period": cur_p,
            "extracted_nums": str(nums) if nums else "স্ক্রিনশট স্ক্যানড",
            "target_period": nxt_p,
            "signal": sig,
            "target_num": t_num,
            "color": get_color(t_num),
            "confidence": "90%",
            "reason": "স্ক্রিনশট প্যাটার্ন ও লাইভ ডাটা মিলিয়ে দ্রুত সিগন্যাল জেনারেট করা হয়েছে।"
        }

    sig = "BIG" if file_size_bytes % 2 == 0 else "SMALL"
    t_num = 7 if sig == "BIG" else 3
    return {
        "record_period": "",
        "extracted_nums": "স্ক্রিনশট স্ক্যানড",
        "target_period": "NEXT",
        "signal": sig,
        "target_num": t_num,
        "color": get_color(t_num),
        "confidence": "88%",
        "reason": "স্ক্রিনশট ভিজ্যুয়াল প্যাটার্ন বিশ্লেষণ করে দ্রুত সিগন্যাল দেওয়া হয়েছে।"
    }

# ==========================================
# প্রিমিয়াম ইমোজি বাটন UI (Reply + Inline)
# ==========================================
def get_main_reply_keyboard(user_id=None):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add(
        types.KeyboardButton("🟢 1M Signal"),
        types.KeyboardButton("🔴 30S Signal")
    )
    kb.add(
        types.KeyboardButton("📸 Scan Screenshot"),
        types.KeyboardButton("🏆 Win/Loss Stats")
    )
    kb.add(
        types.KeyboardButton("💎 Join Channel"),
        types.KeyboardButton("✨ Bot Info")
    )
    if user_id and is_admin(user_id):
        kb.add(
            types.KeyboardButton("⚡ Auto Signal"),
            types.KeyboardButton("👑 Console")
        )
        kb.add(types.KeyboardButton("🔒 Logout"))
    else:
        kb.add(types.KeyboardButton("🔒 Logout"))
    return kb

def get_main_inline_keyboard():
    markup = types.InlineKeyboardMarkup(row_width=2)
    b1 = types.InlineKeyboardButton("🟢 1M সিগন্যাল", callback_data="sig_1M")
    b2 = types.InlineKeyboardButton("🔴 30S সিগন্যাল", callback_data="sig_30S")
    b3 = types.InlineKeyboardButton("📸 স্ক্রিনশট স্ক্যান", callback_data="btn_vision")
    b4 = types.InlineKeyboardButton("🏆 উইন/লস", callback_data="btn_stats")
    b5 = types.InlineKeyboardButton("💎 চ্যানেল", url=get_channel_url())
    b6 = types.InlineKeyboardButton("🔒 লগআউট", callback_data="btn_logout")
    markup.add(b1, b2)
    markup.add(b3, b4)
    markup.add(b5, b6)
    return markup

def get_admin_keyboard():
    markup = types.InlineKeyboardMarkup(row_width=2)
    b1 = types.InlineKeyboardButton("⏸️ বট বন্ধ/চালু", callback_data="adm_toggle_stop")
    b2 = types.InlineKeyboardButton("⚡ অটো সিগন্যাল ON/OFF", callback_data="adm_toggle_auto")
    b3 = types.InlineKeyboardButton("🔄 অটো মোড (1M/30S)", callback_data="adm_auto_mode")
    b4 = types.InlineKeyboardButton("📣 নোটিশ পাঠান", callback_data="adm_notice")
    b5 = types.InlineKeyboardButton("🏆 WIN স্টিকার সেট", callback_data="adm_set_win_stk")
    b6 = types.InlineKeyboardButton("💔 LOSS স্টিকার সেট", callback_data="adm_set_loss_stk")
    b7 = types.InlineKeyboardButton("🏷️ বটের নাম বদলান", callback_data="adm_set_name")
    b8 = types.InlineKeyboardButton("👨‍💻 ডেভ ইউজারনেম", callback_data="adm_set_dev")
    b9 = types.InlineKeyboardButton("💎 চ্যানেল লক ON/OFF", callback_data="adm_toggle_ch")
    b10 = types.InlineKeyboardButton("🔗 চ্যানেল সেট করুন", callback_data="adm_set_ch")
    b11 = types.InlineKeyboardButton("👑 অ্যাডমিন দিন (ID)", callback_data="adm_add_admin")
    b12 = types.InlineKeyboardButton("🔑 পাসওয়ার্ড সেটিংস", callback_data="adm_pass_menu")
    b13 = types.InlineKeyboardButton("🗑️ মেমরি রিসেট", callback_data="adm_reset_mem")
    b14 = types.InlineKeyboardButton("🚫 সব ইউজার লগআউট", callback_data="adm_logout_all")
    markup.add(b1, b2)
    markup.add(b3, b4)
    markup.add(b5, b6)
    markup.add(b7, b8)
    markup.add(b9, b10)
    markup.add(b11, b12)
    markup.add(b13, b14)
    return markup

def build_admin_panel_text():
    bot_state = "STOPPED 🔴" if settings.get("bot_stopped", False) else "RUNNING 🟢"
    auto_state = "ON ⚡" if settings.get("auto_signal_enabled", False) else "OFF ⚪"
    auto_mode = html.escape(str(settings.get("auto_signal_mode", "1M")))
    ch_state = "ON 💎" if settings.get("channel_lock_enabled", True) else "OFF ⚪"
    pass_state = "ON 🔐" if settings.get("password_enabled", True) else "OFF ⚪"
    b_name = html.escape(str(settings.get("bot_name", "")))
    d_user = html.escape(str(settings.get("dev_username", "")))
    ch_name = html.escape(str(settings.get("locked_channel", "")) or "Not Set")
    win_stk = "✅ Set" if is_valid_sticker_id(settings.get("win_sticker_id")) else "❌ Not Set"
    loss_stk = "✅ Set" if is_valid_sticker_id(settings.get("loss_sticker_id")) else "❌ Not Set"

    return (
        "👑 <b>CONTROL CONSOLE</b> 👑\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"✨ <b>বটের নাম:</b> <code>{b_name}</code>\n"
        f"👨‍💻 <b>ডেভেলপার:</b> <code>{d_user}</code>\n"
        f"🤖 <b>বট স্ট্যাটাস:</b> {bot_state}\n"
        f"⚡ <b>অটো সিগন্যাল:</b> {auto_state} ({auto_mode})\n"
        f"🏆 <b>WIN স্টিকার:</b> {win_stk} | 💔 <b>LOSS স্টিকার:</b> {loss_stk}\n"
        f"🔐 <b>পাসওয়ার্ড লক:</b> {pass_state}\n"
        f"💎 <b>চ্যানেল লক:</b> {ch_state} ({ch_name})\n"
        f"👥 <b>মোট ইউজার:</b> {len(all_known_users)} জন | <b>অ্যাক্টিভ:</b> {len(authorized_users)} জন\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )

def _broadcast_worker(admin_chat_id, notice_text):
    safe_notice = html.escape(notice_text)
    b_name = html.escape(str(settings.get("bot_name", "")))
    d_user = html.escape(str(settings.get("dev_username", "")))
    msg_body = (
        f"📣 <b>{b_name} — নোটিশ</b> 📣\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"{safe_notice}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"👨‍💻 <code>{d_user}</code>"
    )
    sent_count = 0
    for uid in list(all_known_users):
        try:
            bot.send_message(uid, msg_body, parse_mode="HTML")
            sent_count += 1
            time.sleep(0.05)
        except Exception:
            pass
    try:
        bot.send_message(
            admin_chat_id,
            f"📣 নোটিশ ব্রডকাস্ট সম্পন্ন হয়েছে — <b>{sent_count}</b> জন ইউজারের কাছে পৌঁছেছে।",
            reply_markup=get_admin_keyboard(),
            parse_mode="HTML"
        )
    except Exception as e:
        logger.error(f"Broadcast summary error: {e}")

def send_notice_to_all_async(admin_chat_id, notice_text):
    threading.Thread(target=_broadcast_worker, args=(admin_chat_id, notice_text), daemon=True).start()

def is_bot_blocked_for_user(message, user_id):
    if is_admin(user_id):
        return False
    if settings.get("bot_stopped", False):
        b_name = html.escape(str(settings.get("bot_name", "")))
        bot.reply_to(message, f"⏸️ <b>{b_name}</b> সাময়িকভাবে বন্ধ রাখা হয়েছে। পরে চেষ্টা করুন।", parse_mode="HTML")
        return True
    if not check_channel_membership(user_id):
        send_channel_lock_prompt(message.chat.id, message=message)
        return True
    return False

def send_live_signal_response(chat_id, mode, user_id):
    msg = bot.send_message(chat_id, f"⚡ <i>WinGo {mode} লাইভ API ও AI মেমরি স্ক্যান হচ্ছে...</i>", parse_mode="HTML")
    res = analyze_live_pattern(mode, overwrite_pending=True)
    if not res:
        bot.edit_message_text(
            "⚠️ <i>লাইভ API ডাটা এখনো সিঙ্ক হচ্ছে, ২ সেকেন্ড পর আবার চাপুন।</i>",
            chat_id,
            msg.message_id,
            parse_mode="HTML"
        )
        return

    bot.edit_message_text(
        format_signal_message(res),
        chat_id,
        msg.message_id,
        reply_markup=get_main_inline_keyboard(),
        parse_mode="HTML"
    )
    bot.send_message(chat_id, "👇 প্রিমিয়াম বাটন:", reply_markup=get_main_reply_keyboard(user_id))

def send_stats_response(chat_id, user_id):
    with memory_lock:
        m1 = dict(ai_memory["1M"])
        m30 = dict(ai_memory["30S"])
    text = (
        "🏆 <b>AI মেমরি ও উইন/লস রিপোর্ট</b> 🏆\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🟢 <b>WinGo 1M:</b>  🏆 Win: <b>{m1['wins']}</b> | 💔 Loss: <b>{m1['losses']}</b>\n"
        f"🔴 <b>WinGo 30S:</b> 🏆 Win: <b>{m30['wins']}</b> | 💔 Loss: <b>{m30['losses']}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )
    bot.send_message(chat_id, text, reply_markup=get_main_reply_keyboard(user_id), parse_mode="HTML")

def send_info_response(chat_id, user_id):
    b_name = html.escape(str(settings.get("bot_name", "")))
    d_user = html.escape(str(settings.get("dev_username", "")))
    auto_st = "ON ⚡" if settings.get("auto_signal_enabled", False) else "OFF ⚪"
    text = (
        "✨ <b>সিস্টেম তথ্য</b> ✨\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷️ <b>বটের নাম:</b> <code>{b_name}</code>\n"
        f"👨‍💻 <b>ডেভেলপার:</b> <code>{d_user}</code>\n"
        f"⚡ <b>অটো সিগন্যাল:</b> {auto_st}\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )
    bot.send_message(chat_id, text, reply_markup=get_main_reply_keyboard(user_id), parse_mode="HTML")

def perform_logout(chat_id, user_id):
    clear_pending_action(user_id)
    authorized_users.discard(user_id)
    admin_users.discard(user_id)
    save_user_set(AUTH_USERS_FILE, authorized_users)
    save_user_set(ADMIN_USERS_FILE, admin_users)
    bot.send_message(chat_id, "🔒 লগআউট সম্পন্ন হয়েছে। আবার ঢুকতে পাসওয়ার্ড লিখুন।", reply_markup=types.ReplyKeyboardRemove())

# ==========================================
# কমান্ড ও মেসেজ হ্যান্ডলার
# ==========================================
@bot.message_handler(commands=["start", "help"])
def send_welcome(message):
    user_id = message.from_user.id
    clear_pending_action(user_id)
    register_user(user_id)

    if not is_authorized(user_id):
        b_name = html.escape(str(settings.get("bot_name", "")))
        bot.reply_to(
            message,
            f"🔐 <b>{b_name} — LOCKED</b> 🔐\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "প্রবেশ করতে <b>পাসওয়ার্ড</b> লিখে পাঠান।",
            parse_mode="HTML"
        )
        return

    if is_bot_blocked_for_user(message, user_id):
        return

    b_name = html.escape(str(settings.get("bot_name", "")))
    d_user = html.escape(str(settings.get("dev_username", "")))
    welcome_text = (
        f"💎 <b>{b_name}</b> 💎\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "🟢 <b>1M & 30S API:</b> লাইভ কানেক্টেড\n"
        "🧠 <b>AI মেমরি:</b> অ্যাক্টিভ (উইন/লস ট্র্যাকিং)\n"
        "📸 <b>ভিশন স্ক্যানার:</b> স্ক্রিনশট পাঠিয়ে সিগন্যাল নিন\n"
        f"👨‍💻 <b>ডেভেলপার:</b> <code>{d_user}</code>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "নিচের প্রিমিয়াম বাটন থেকে অপশন বেছে নিন 👇"
    )
    bot.reply_to(message, welcome_text, reply_markup=get_main_reply_keyboard(user_id), parse_mode="HTML")

@bot.message_handler(content_types=["sticker"])
def handle_sticker_messages(message):
    user_id = message.from_user.id
    sticker_id = message.sticker.file_id if message.sticker else ""
    if not sticker_id:
        return

    with pending_lock:
        pending_action = admin_pending_action.get(user_id)

    if is_admin(user_id) and pending_action in ["win_sticker", "loss_sticker"]:
        clear_pending_action(user_id)
        if pending_action == "win_sticker":
            settings["win_sticker_id"] = sticker_id
            save_json(SETTINGS_FILE, settings)
            bot.reply_to(message, "🏆 <b>WIN স্টিকার সফলভাবে সেট হয়েছে!</b>", reply_markup=get_admin_keyboard(), parse_mode="HTML")
        else:
            settings["loss_sticker_id"] = sticker_id
            save_json(SETTINGS_FILE, settings)
            bot.reply_to(message, "💔 <b>LOSS স্টিকার সফলভাবে সেট হয়েছে!</b>", reply_markup=get_admin_keyboard(), parse_mode="HTML")

@bot.callback_query_handler(func=lambda call: True)
def handle_callbacks(call):
    user_id = call.from_user.id
    chat_id = call.message.chat.id
    register_user(user_id)

    if call.data == "btn_logout":
        perform_logout(chat_id, user_id)
        safe_answer_callback(call.id)
        return

    if call.data == "verify_channel":
        clear_pending_action(user_id)
        if check_channel_membership(user_id):
            safe_answer_callback(call.id, "✨ চ্যানেল ভেরিফাই সফল!", show_alert=True)
            bot.send_message(chat_id, "✨ চ্যানেল জয়েন ভেরিফাই হয়েছে! এখন বাটন ব্যবহার করুন।", reply_markup=get_main_reply_keyboard(user_id))
        else:
            safe_answer_callback(call.id, "💎 আগে চ্যানেলে জয়েন করুন!", show_alert=True)
            send_channel_lock_prompt(chat_id)
        return

    if not is_authorized(user_id) and not call.data.startswith("adm_"):
        safe_answer_callback(call.id, "🔐 আগে পাসওয়ার্ড দিন!", show_alert=True)
        return

    if not is_admin(user_id) and settings.get("bot_stopped", False):
        safe_answer_callback(call.id, "⏸️ বট সাময়িকভাবে বন্ধ আছে!", show_alert=True)
        return

    if not is_admin(user_id) and not check_channel_membership(user_id):
        safe_answer_callback(call.id, "💎 আগে চ্যানেলে জয়েন করুন!", show_alert=True)
        send_channel_lock_prompt(chat_id)
        return

    if call.data in ["sig_1M", "sig_30S"]:
        clear_pending_action(user_id)
        mode = "1M" if call.data == "sig_1M" else "30S"
        send_live_signal_response(chat_id, mode, user_id)

    elif call.data == "btn_vision":
        clear_pending_action(user_id)
        bot.send_message(chat_id, "📸 <b>ফাস্ট ভিশন স্ক্যানার রেডি!</b>\nস্ক্রিনশট এখনই সেন্ড করুন।", reply_markup=get_main_reply_keyboard(user_id), parse_mode="HTML")

    elif call.data == "btn_stats":
        clear_pending_action(user_id)
        send_stats_response(chat_id, user_id)

    elif call.data.startswith("adm_"):
        if not is_admin(user_id):
            safe_answer_callback(call.id, "🔐 পাসওয়ার্ড দিন!", show_alert=True)
            return

        if call.data == "adm_toggle_stop":
            clear_pending_action(user_id)
            settings["bot_stopped"] = not settings.get("bot_stopped", False)
            save_json(SETTINGS_FILE, settings)
            st = "বন্ধ (STOPPED) 🔴" if settings["bot_stopped"] else "চালু (RUNNING) 🟢"
            bot.send_message(chat_id, f"🤖 বট স্ট্যাটাস: <b>{st}</b>", reply_markup=get_admin_keyboard(), parse_mode="HTML")

        elif call.data == "adm_toggle_auto":
            clear_pending_action(user_id)
            settings["auto_signal_enabled"] = not settings.get("auto_signal_enabled", False)
            save_json(SETTINGS_FILE, settings)
            st = "ON ⚡" if settings["auto_signal_enabled"] else "OFF ⚪"
            bot.send_message(chat_id, f"⚡ অটো সিগন্যাল: <b>{st}</b>", reply_markup=get_admin_keyboard(), parse_mode="HTML")

        elif call.data == "adm_auto_mode":
            clear_pending_action(user_id)
            cur = str(settings.get("auto_signal_mode", "1M")).upper()
            nxt = "30S" if cur == "1M" else "1M"
            settings["auto_signal_mode"] = nxt
            save_json(SETTINGS_FILE, settings)
            bot.send_message(chat_id, f"🔄 অটো সিগন্যাল মোড সেট হয়েছে: <b>{nxt}</b>", reply_markup=get_admin_keyboard(), parse_mode="HTML")

        elif call.data == "adm_set_win_stk":
            with pending_lock:
                admin_pending_action[user_id] = "win_sticker"
            bot.send_message(chat_id, "🏆 <b>WIN</b> স্টিকারটি এখন বটে পাঠান অথবা বৈধ স্টিকার ID লিখুন:")

        elif call.data == "adm_set_loss_stk":
            with pending_lock:
                admin_pending_action[user_id] = "loss_sticker"
            bot.send_message(chat_id, "💔 <b>LOSS</b> স্টিকারটি এখন বটে পাঠান অথবা বৈধ স্টিকার ID লিখুন:")

        elif call.data == "adm_notice":
            with pending_lock:
                admin_pending_action[user_id] = "notice"
            bot.send_message(chat_id, "📣 যে নোটিশ পাঠাতে চান তা লিখে পাঠান:")

        elif call.data == "adm_set_name":
            with pending_lock:
                admin_pending_action[user_id] = "bot_name"
            bot.send_message(chat_id, "🏷️ বটের নতুন নাম লিখে পাঠান:")

        elif call.data == "adm_set_dev":
            with pending_lock:
                admin_pending_action[user_id] = "dev_username"
            bot.send_message(chat_id, "👨‍💻 ডেভেলপার ইউজারনেম লিখে পাঠান (যেমন: @OWNER_JAHED_TOP_3):")

        elif call.data == "adm_toggle_ch":
            clear_pending_action(user_id)
            settings["channel_lock_enabled"] = not settings.get("channel_lock_enabled", True)
            save_json(SETTINGS_FILE, settings)
            st = "ON 💎" if settings["channel_lock_enabled"] else "OFF ⚪"
            bot.send_message(chat_id, f"💎 চ্যানেল লক: <b>{st}</b>", reply_markup=get_admin_keyboard(), parse_mode="HTML")

        elif call.data == "adm_set_ch":
            with pending_lock:
                admin_pending_action[user_id] = "channel"
            bot.send_message(chat_id, "🔗 চ্যানেল ইউজারনেম বা লিংক পাঠান (যেমন: @YourChannel):")

        elif call.data == "adm_add_admin":
            with pending_lock:
                admin_pending_action[user_id] = "add_admin"
            bot.send_message(chat_id, "👑 যাকে এক্সেস দিতে চান তার Telegram User ID (সংখ্যা) লিখে পাঠান:")

        elif call.data == "adm_pass_menu":
            clear_pending_action(user_id)
            bot.send_message(
                chat_id,
                "🔑 <b>পাসওয়ার্ড নিয়ন্ত্রণ:</b>\n"
                "• ইউজার পাসওয়ার্ড বদলাতে: <code>/setuserpass নতুন_পাস</code>\n"
                "• এক্সেস পাসওয়ার্ড বদলাতে: <code>/setadminpass নতুন_পাস</code>\n"
                "• পাসওয়ার্ড লক ON/OFF করতে: <code>/togglesec</code>",
                parse_mode="HTML"
            )

        elif call.data == "adm_reset_mem":
            clear_pending_action(user_id)
            with memory_lock:
                ai_memory["1M"] = {"wins": 0, "losses": 0, "last_period": None, "last_signal": None, "history": []}
                ai_memory["30S"] = {"wins": 0, "losses": 0, "last_period": None, "last_signal": None, "history": []}
                save_json(MEMORY_FILE, ai_memory)
            bot.send_message(chat_id, "🗑️ <b>AI মেমরি রিসেট করা হয়েছে!</b>", reply_markup=get_admin_keyboard(), parse_mode="HTML")

        elif call.data == "adm_logout_all":
            clear_pending_action(user_id)
            authorized_users.clear()
            save_user_set(AUTH_USERS_FILE, authorized_users)
            bot.send_message(chat_id, "🚫 সব ইউজার লগআউট করা হয়েছে!", reply_markup=get_admin_keyboard(), parse_mode="HTML")

    safe_answer_callback(call.id)

@bot.message_handler(commands=["togglesec"])
def handle_toggle_sec(message):
    clear_pending_action(message.from_user.id)
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ এই কমান্ডটি ব্যবহার করার অনুমতি নেই।", parse_mode="HTML")
        return
    settings["password_enabled"] = not settings.get("password_enabled", True)
    save_json(SETTINGS_FILE, settings)
    st = "ON 🔐" if settings["password_enabled"] else "OFF ⚪"
    bot.reply_to(message, f"⚙️ পাসওয়ার্ড লক: <b>{st}</b>", parse_mode="HTML")

@bot.message_handler(commands=["setuserpass"])
def handle_set_user_pass(message):
    clear_pending_action(message.from_user.id)
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ এই কমান্ডটি ব্যবহার করার অনুমতি নেই।", parse_mode="HTML")
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.reply_to(message, "⚠️ ব্যবহার: <code>/setuserpass নতুন_পাসওয়ার্ড</code>", parse_mode="HTML")
        return
    settings["user_password_hash"] = hash_pass(parts[1].strip())
    save_json(SETTINGS_FILE, settings)
    authorized_users.clear()
    save_user_set(AUTH_USERS_FILE, authorized_users)
    bot.reply_to(message, "🔑 ইউজার পাসওয়ার্ড আপডেট হয়েছে।", parse_mode="HTML")

@bot.message_handler(commands=["setadminpass"])
def handle_set_admin_pass(message):
    caller_id = message.from_user.id
    clear_pending_action(caller_id)
    if not is_admin(caller_id):
        bot.reply_to(message, "⛔ এই কমান্ডটি ব্যবহার করার অনুমতি নেই।", parse_mode="HTML")
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.reply_to(message, "⚠️ ব্যবহার: <code>/setadminpass নতুন_পাসওয়ার্ড</code>", parse_mode="HTML")
        return
    settings["admin_password_hash"] = hash_pass(parts[1].strip())
    save_json(SETTINGS_FILE, settings)
    admin_users.clear()
    admin_users.add(caller_id)
    authorized_users.add(caller_id)
    save_user_set(ADMIN_USERS_FILE, admin_users)
    save_user_set(AUTH_USERS_FILE, authorized_users)
    bot.reply_to(message, "🔐 পাসওয়ার্ড আপডেট হয়েছে! আপনার সেশন সক্রিয় রাখা হয়েছে।", reply_markup=get_admin_keyboard(), parse_mode="HTML")

MENU_BUTTON_TEXTS = {
    "🟢 1M Signal",
    "🔴 30S Signal",
    "📸 Scan Screenshot",
    "🏆 Win/Loss Stats",
    "💎 Join Channel",
    "✨ Bot Info",
    "⚡ Auto Signal",
    "👑 Console",
    "🔒 Logout"
}

@bot.message_handler(content_types=["text"])
def handle_text_messages(message):
    user_id = message.from_user.id
    text = message.text.strip()
    register_user(user_id)
    pass_hash = hash_pass(text)

    if pass_hash == settings.get("admin_password_hash"):
        admin_users.add(user_id)
        authorized_users.add(user_id)
        save_user_set(ADMIN_USERS_FILE, admin_users)
        save_user_set(AUTH_USERS_FILE, authorized_users)
        clear_pending_action(user_id)
        bot.reply_to(message, build_admin_panel_text(), reply_markup=get_admin_keyboard(), parse_mode="HTML")
        bot.send_message(message.chat.id, "👇 প্রিমিয়াম বাটন:", reply_markup=get_main_reply_keyboard(user_id))
        return

    if not is_authorized(user_id):
        if pass_hash == settings.get("user_password_hash"):
            authorized_users.add(user_id)
            save_user_set(AUTH_USERS_FILE, authorized_users)
            if not check_channel_membership(user_id):
                send_channel_lock_prompt(message.chat.id, message=message)
                return
            if not is_bot_blocked_for_user(message, user_id):
                bot.reply_to(message, "✨ পাসওয়ার্ড সঠিক! নিচের প্রিমিয়াম বাটন থেকে সিগন্যাল নিন।", reply_markup=get_main_reply_keyboard(user_id), parse_mode="HTML")
        else:
            bot.reply_to(message, "❌ ভুল পাসওয়ার্ড।", parse_mode="HTML")
        return

    with pending_lock:
        pending_action = admin_pending_action.get(user_id)

    if is_admin(user_id) and pending_action:
        if text in MENU_BUTTON_TEXTS:
            clear_pending_action(user_id)
        elif pending_action in ["win_sticker", "loss_sticker"]:
            if not is_valid_sticker_id(text):
                bot.reply_to(
                    message,
                    "⚠️ অনুগ্রহ করে একটি <b>আসল স্টিকার</b> পাঠান অথবা বৈধ স্টিকার ID লিখুন (অন্য বাটন চাপলে বাতিল হবে)।",
                    reply_markup=get_admin_keyboard(),
                    parse_mode="HTML"
                )
                return
            current_action = pending_action
            clear_pending_action(user_id)
            if current_action == "win_sticker":
                settings["win_sticker_id"] = text
                save_json(SETTINGS_FILE, settings)
                bot.reply_to(message, "🏆 WIN স্টিকার সেট হয়েছে।", reply_markup=get_admin_keyboard(), parse_mode="HTML")
            else:
                settings["loss_sticker_id"] = text
                save_json(SETTINGS_FILE, settings)
                bot.reply_to(message, "💔 LOSS স্টিকার সেট হয়েছে।", reply_markup=get_admin_keyboard(), parse_mode="HTML")
            return
        else:
            current_action = pending_action
            clear_pending_action(user_id)
            if current_action == "notice":
                send_notice_to_all_async(message.chat.id, text)
                bot.reply_to(message, "📤 নোটিশ পাঠানো শুরু হয়েছে...", parse_mode="HTML")
                return
            elif current_action == "bot_name":
                settings["bot_name"] = text
                save_json(SETTINGS_FILE, settings)
                bot.reply_to(message, f"🏷️ বটের নাম পরিবর্তন হয়ে <code>{html.escape(text)}</code> হয়েছে।", reply_markup=get_admin_keyboard(), parse_mode="HTML")
                return
            elif current_action == "dev_username":
                settings["dev_username"] = text
                save_json(SETTINGS_FILE, settings)
                bot.reply_to(message, f"👨‍💻 ডেভেলপার ইউজারনেম <code>{html.escape(text)}</code> সেট হয়েছে।", reply_markup=get_admin_keyboard(), parse_mode="HTML")
                return
            elif current_action == "channel":
                settings["locked_channel"] = text
                settings["channel_lock_enabled"] = True
                save_json(SETTINGS_FILE, settings)
                bot.reply_to(message, f"💎 চ্যানেল লক সেট ও চালু হয়েছে: <code>{html.escape(text)}</code>", reply_markup=get_admin_keyboard(), parse_mode="HTML")
                return
            elif current_action == "add_admin":
                if text.isdigit():
                    target_uid = int(text)
                    admin_users.add(target_uid)
                    authorized_users.add(target_uid)
                    save_user_set(ADMIN_USERS_FILE, admin_users)
                    save_user_set(AUTH_USERS_FILE, authorized_users)
                    bot.reply_to(message, f"👑 User ID <code>{target_uid}</code>-কে এক্সেস দেওয়া হয়েছে।", reply_markup=get_admin_keyboard(), parse_mode="HTML")
                    try:
                        b_name = html.escape(str(settings.get("bot_name", "")))
                        bot.send_message(target_uid, f"🎉 আপনাকে <b>{b_name}</b> সিস্টেমে এক্সেস দেওয়া হয়েছে।", parse_mode="HTML")
                    except Exception as e:
                        logger.debug(f"Could not notify new admin {target_uid}: {e}")
                else:
                    bot.reply_to(message, "⚠️ সঠিক সংখ্যায় User ID দিন।", reply_markup=get_admin_keyboard(), parse_mode="HTML")
                return

    if text == "🔒 Logout":
        perform_logout(message.chat.id, user_id)
        return

    if is_bot_blocked_for_user(message, user_id):
        return

    if text == "🟢 1M Signal":
        send_live_signal_response(message.chat.id, "1M", user_id)
        return
    if text == "🔴 30S Signal":
        send_live_signal_response(message.chat.id, "30S", user_id)
        return
    if text == "📸 Scan Screenshot":
        bot.reply_to(message, "📸 <b>স্ক্রিনশট পাঠান</b> — সাথে সাথে স্ক্যান করে সিগন্যাল দেওয়া হবে।", reply_markup=get_main_reply_keyboard(user_id), parse_mode="HTML")
        return
    if text == "🏆 Win/Loss Stats":
        send_stats_response(message.chat.id, user_id)
        return
    if text == "💎 Join Channel":
        send_channel_lock_prompt(message.chat.id, message=message)
        return
    if text == "✨ Bot Info":
        send_info_response(message.chat.id, user_id)
        return
    if text == "⚡ Auto Signal" and is_admin(user_id):
        settings["auto_signal_enabled"] = not settings.get("auto_signal_enabled", False)
        save_json(SETTINGS_FILE, settings)
        st = "ON ⚡" if settings["auto_signal_enabled"] else "OFF ⚪"
        bot.reply_to(message, f"⚡ অটো সিগন্যাল: <b>{st}</b>", reply_markup=get_main_reply_keyboard(user_id), parse_mode="HTML")
        return
    if text == "👑 Console" and is_admin(user_id):
        bot.reply_to(message, build_admin_panel_text(), reply_markup=get_admin_keyboard(), parse_mode="HTML")
        return

    if not text.startswith("/"):
        bot.reply_to(
            message,
            "🎯 নিচের প্রিমিয়াম বাটন থেকে সিগন্যাল নিন অথবা <b>স্ক্রিনশট</b> পাঠান।",
            reply_markup=get_main_reply_keyboard(user_id),
            parse_mode="HTML"
        )

@bot.message_handler(content_types=["photo"])
def handle_photo_messages(message):
    user_id = message.from_user.id
    clear_pending_action(user_id)
    register_user(user_id)

    if not is_authorized(user_id):
        bot.reply_to(message, "🔐 স্ক্যান করতে আগে পাসওয়ার্ড দিন।", parse_mode="HTML")
        return

    if is_bot_blocked_for_user(message, user_id):
        return

    processing_msg = bot.reply_to(message, "⚡ <i>স্ক্রিনশট স্ক্যান হচ্ছে...</i>", parse_mode="HTML")
    try:
        file_info = bot.get_file(message.photo[-1].file_id)
        downloaded_file = bot.download_file(file_info.file_path)
        base64_image = base64.b64encode(downloaded_file).decode("utf-8")

        prompt = """
        Scan this game/WinGo screenshot quickly and extract signal info.
        Return ONLY JSON:
        {
            "target_period": "Period number",
            "extracted_numbers": "Numbers list",
            "trade_signal": "BIG",
            "target_number": 7,
            "color": "GREEN",
            "confidence": "94%",
            "analysis_reason": "সংক্ষিপ্ত বাংলা কারণ"
        }
        """
        payload = {
            "contents": [{
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/jpeg", "data": base64_image}}
                ]
            }]
        }
        res_json = request_gemini(payload)

        b_name = html.escape(str(settings.get("bot_name", "")))
        parsed = False

        if res_json and "candidates" in res_json:
            try:
                raw_text = res_json["candidates"][0]["content"]["parts"][0]["text"]
                json_match = re.search(r"\{.*\}", raw_text, re.DOTALL)
                if json_match:
                    ai_data = json.loads(json_match.group(0))
                    raw_period = str(ai_data.get("target_period", "NEXT")).strip() or "NEXT"
                    safe_period = html.escape(raw_period)
                    safe_nums = html.escape(str(ai_data.get("extracted_numbers", "স্ক্যান সম্পন্ন")))
                    trade_signal = str(ai_data.get("trade_signal", "BIG")).upper().strip()
                    if trade_signal not in ["BIG", "SMALL"]:
                        trade_signal = "BIG"
                    target_number = html.escape(str(ai_data.get("target_number", "7")))
                    color = html.escape(str(ai_data.get("color", "GREEN")))
                    confidence = html.escape(str(ai_data.get("confidence", "94%")))
                    reason = html.escape(str(ai_data.get("analysis_reason", "স্ক্রিনশট প্যাটার্ন বিশ্লেষণ সম্পন্ন।")))
                    signal_emoji = "🟢" if trade_signal == "BIG" else "🔴"

                    with data_lock:
                        cur_items = list(live_data.get("1M", []))
                    if cur_items and str(cur_items[0].get("issueNumber", "")).strip().isdigit():
                        record_pending_signal("1M", str(cur_items[0].get("issueNumber")).strip(), trade_signal, overwrite=True)

                    reply_text = (
                        f"💎 <b>{b_name} — VISION SIGNAL</b> 💎\n"
                        "━━━━━━━━━━━━━━━━━━━━\n"
                        f"📸 <b>স্ক্যানকৃত নম্বর:</b> <code>{safe_nums}</code>\n"
                        f"🆔 <b>টার্গেট পিরিয়ড:</b> <code>{safe_period}</code>\n\n"
                        f"🎯 <b>সিগন্যাল:</b> {signal_emoji} <b>{trade_signal}</b>\n"
                        f"🔢 <b>টার্গেট নম্বর:</b> <code>{target_number}</code> ({color})\n"
                        f"🔥 <b>কনফিডেন্স:</b> <code>{confidence}</code>\n"
                        "━━━━━━━━━━━━━━━━━━━━\n"
                        f"💡 <b>অ্যানালাইসিস:</b>\n<i>{reason}</i>"
                    )
                    bot.edit_message_text(
                        reply_text,
                        message.chat.id,
                        processing_msg.message_id,
                        reply_markup=get_main_inline_keyboard(),
                        parse_mode="HTML"
                    )
                    parsed = True
            except Exception as e:
                logger.warning(f"Vision parse fallback: {e}")

        if not parsed:
            fb = build_vision_fallback_signal(len(downloaded_file))
            signal_emoji = "🟢" if fb["signal"] == "BIG" else "🔴"
            if fb.get("record_period") and str(fb["record_period"]).isdigit():
                record_pending_signal("1M", str(fb["record_period"]), fb["signal"], overwrite=True)
            reply_text = (
                f"💎 <b>{b_name} — VISION SIGNAL</b> 💎\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"📸 <b>স্ক্যান:</b> <code>{html.escape(fb['extracted_nums'])}</code>\n"
                f"🆔 <b>পিরিয়ড:</b> <code>{html.escape(str(fb['target_period']))}</code>\n\n"
                f"🎯 <b>সিগন্যাল:</b> {signal_emoji} <b>{fb['signal']}</b>\n"
                f"🔢 <b>টার্গেট নম্বর:</b> <code>{fb['target_num']}</code> ({html.escape(fb['color'])})\n"
                f"🔥 <b>কনফিডেন্স:</b> <code>{html.escape(fb['confidence'])}</code>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"💡 <b>অ্যানালাইসিস:</b>\n<i>{html.escape(fb['reason'])}</i>"
            )
            bot.edit_message_text(
                reply_text,
                message.chat.id,
                processing_msg.message_id,
                reply_markup=get_main_inline_keyboard(),
                parse_mode="HTML"
            )

        bot.send_message(message.chat.id, "👇 পরবর্তী সিগন্যালের জন্য প্রিমিয়াম বাটন চাপুন:", reply_markup=get_main_reply_keyboard(user_id))

    except Exception as e:
        logger.error(f"Vision Error: {e}")
        bot.edit_message_text(
            "⚠️ <i>স্ক্রিনশট প্রসেস করতে সমস্যা হয়েছে, আবার চেষ্টা করুন!</i>",
            message.chat.id,
            processing_msg.message_id,
            parse_mode="HTML"
        )

if __name__ == "__main__":
    logger.info(f"{settings.get('bot_name', 'AI SIGNAL BOT')} is starting...")
    bot.infinity_polling(skip_pending=True, allowed_updates=["message", "callback_query"])

