import asyncio
import html
import logging
import io
import sqlite3
import os
import random
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import aiosqlite
from aiohttp import web
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import BaseFilter, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           Message, BufferedInputFile, ChatJoinRequest)
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

logging.basicConfig(level=logging.INFO)

TOKEN = os.getenv("BOT_TOKEN", "")
OWNERS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x}
DB_PATH = os.getenv("DB_PATH", "bot.db")
TZ = ZoneInfo(os.getenv("TIMEZONE", "Asia/Tashkent"))

bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())
db: aiosqlite.Connection = None  # type: ignore
_me = None



# ───────────────────────── Tugmalar ─────────────────────────
B_CODE, B_ALL, B_SEARCH, B_FAV, B_ADMIN = ("🔢 Kod orqali topish", "📚 Barcha animelar",
                                           "🔎 Qidiruv", "⭐ Sevimlilar", "🛠 Admin panel")
A_ADD, A_EP, A_DEL = "➕ Anime qo'shish", "🎞 Qism qo'shish", "🗑 Anime o'chirish"
A_FORCE, A_POSTCH = "📢 Majburiy kanallar", "📣 Post kanallar"
A_POST, A_SCH = "📤 Post yuborish", "📅 Rejalashtirilgan postlar"
A_STICK, A_CAST, A_ADMINS = "🎭 Stikerlar", "📨 Xabar yuborish", "👮 Adminlar"
A_STATS, A_BACK = "📊 Statistika", "⬅️ Asosiy menyu"
A_EDIT, A_BACKUP, A_RESTORE, A_RANDOM = "✏️ Anime tahrirlash", "📦 Backup yaratish", "♻️ Backup tiklash", "🎲 Kunlik tasodifiy post"
A_MEDIA = "🔁 Media ko'chirish"
CANCEL, DONE = "❌ Bekor qilish", "✅ Tugatish"
USER_BTNS = [B_CODE, B_ALL, B_SEARCH, B_FAV]
ADMIN_BTNS = [A_ADD, A_EP, A_EDIT, A_DEL, A_FORCE, A_POSTCH, A_POST, A_SCH, A_RANDOM, A_STICK,
              A_CAST, A_ADMINS, A_STATS, A_BACKUP, A_RESTORE, A_MEDIA, A_BACK, B_ADMIN]


def e(t):
    return html.escape(str(t or ""))


def main_kb(admin=False):
    b = ReplyKeyboardBuilder()
    for t in USER_BTNS:
        b.button(text=t)
    if admin:
        b.button(text=B_ADMIN)
    b.adjust(2)
    return b.as_markup(resize_keyboard=True)


def admin_kb():
    b = ReplyKeyboardBuilder()
    for t in ADMIN_BTNS[:-2] + [A_BACK]:
        b.button(text=t)
    b.adjust(2)
    return b.as_markup(resize_keyboard=True)


def cancel_kb(done=False):
    b = ReplyKeyboardBuilder()
    b.button(text=DONE if done else CANCEL)
    return b.as_markup(resize_keyboard=True)


# ───────────────────────── Baza ─────────────────────────
async def init_db():
    global db
    if DB_PATH != ":memory:":
        folder = os.path.dirname(os.path.abspath(DB_PATH))
        os.makedirs(folder, exist_ok=True)
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    await db.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, username TEXT,
        joined REAL, last_seen REAL);
    CREATE TABLE IF NOT EXISTS admins(id INTEGER PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS anime(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT,
        description TEXT, genre TEXT, poster TEXT, views INTEGER DEFAULT 0, created REAL, year TEXT DEFAULT '', language TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS episodes(id INTEGER PRIMARY KEY AUTOINCREMENT, anime_id INTEGER,
        number INTEGER, file_id TEXT, ftype TEXT, UNIQUE(anime_id, number));
    CREATE TABLE IF NOT EXISTS favorites(user_id INTEGER, anime_id INTEGER,
        PRIMARY KEY(user_id, anime_id));
    CREATE TABLE IF NOT EXISTS channels(chat_id INTEGER, kind TEXT, title TEXT, link TEXT,
        PRIMARY KEY(chat_id, kind));
    CREATE TABLE IF NOT EXISTS stickers(id INTEGER PRIMARY KEY AUTOINCREMENT, file_id TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS schedules(id INTEGER PRIMARY KEY AUTOINCREMENT, anime_id INTEGER,
        next_run REAL, interval_min INTEGER, source TEXT DEFAULT 'manual');
    CREATE TABLE IF NOT EXISTS random_config(id INTEGER PRIMARY KEY CHECK(id=1), count INTEGER, last_date TEXT);
    CREATE TABLE IF NOT EXISTS join_requests(user_id INTEGER, chat_id INTEGER, requested REAL,
        PRIMARY KEY(user_id, chat_id));
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS media_export(anime_id INTEGER, kind TEXT, number INTEGER, message_id INTEGER,
        PRIMARY KEY(anime_id, kind, number));
    CREATE TABLE IF NOT EXISTS media_import(anime_id INTEGER, kind TEXT, number INTEGER,
        PRIMARY KEY(anime_id, kind, number));
    CREATE TABLE IF NOT EXISTS media_pending(anime_id INTEGER, kind TEXT, number INTEGER, file_id TEXT, ftype TEXT,
        PRIMARY KEY(anime_id, kind, number));
    """)
    # Eski bazalar uchun yangi ustunlarni xavfsiz qo'shish
    cols = {r[1] for r in await (await db.execute("PRAGMA table_info(anime)")).fetchall()}
    if "year" not in cols:
        await db.execute("ALTER TABLE anime ADD COLUMN year TEXT DEFAULT ''")
    if "language" not in cols:
        await db.execute("ALTER TABLE anime ADD COLUMN language TEXT DEFAULT ''")
    schedule_cols = {r[1] for r in await (await db.execute("PRAGMA table_info(schedules)")).fetchall()}
    if "source" not in schedule_cols:
        await db.execute("ALTER TABLE schedules ADD COLUMN source TEXT DEFAULT 'manual'")
    await db.commit()


async def fetch(sql, args=()):
    cur = await db.execute(sql, args)
    return await cur.fetchall()


async def one(sql, args=()):
    cur = await db.execute(sql, args)
    return await cur.fetchone()


async def run(sql, args=()):
    cur = await db.execute(sql, args)
    await db.commit()
    return cur.lastrowid


async def scalar(sql, args=()):
    r = await one(sql, args)
    return r[0] if r and r[0] is not None else 0


async def is_admin(uid):
    return uid in OWNERS or bool(await one("SELECT 1 FROM admins WHERE id=?", (uid,)))


class IsAdmin(BaseFilter):
    async def __call__(self, event) -> bool:
        return bool(event.from_user) and await is_admin(event.from_user.id)


# ───────────────────────── Yordamchilar ─────────────────────────
async def bot_username():
    global _me
    if not _me:
        _me = await bot.me()
    return _me.username


async def rand_sticker(chat_id):
    rows = await fetch("SELECT file_id FROM stickers")
    if rows:
        try:
            await bot.send_sticker(chat_id, random.choice(rows)["file_id"])
        except Exception:
            pass


def caption(a, eps):
    desc = (a["description"] or "")[:550]
    return (f"🎬 <b>{e(a['title'])}</b>\n\n🆔 Kod: <code>{a['id']}</code>\n"
            f"🎭 Janr: {e(a['genre'])}\n📅 Yil: {e(a['year'])}\n🌐 Til: {e(a['language'])}\n🎞 Qismlar: {eps}\n👁 Ko'rishlar: {a['views']}\n\n{e(desc)}")


async def anime_kb(aid, uid, page=0):
    per = 20
    eps = await fetch("SELECT number FROM episodes WHERE anime_id=? ORDER BY number", (aid,))
    chunk = eps[page * per:(page + 1) * per]
    b = InlineKeyboardBuilder()
    for r in chunk:
        b.button(text=str(r["number"]), callback_data=f"ep:{aid}:{r['number']}")
    b.adjust(5)
    pages = max(1, (len(eps) + per - 1) // per)
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"epp:{aid}:{page-1}"))
        nav.append(InlineKeyboardButton(text=f"{page+1}/{pages}", callback_data="noop"))
        if page + 1 < pages:
            nav.append(InlineKeyboardButton(text="➡️", callback_data=f"epp:{aid}:{page+1}"))
        b.row(*nav)
    fav = await one("SELECT 1 FROM favorites WHERE user_id=? AND anime_id=?", (uid, aid))
    b.row(InlineKeyboardButton(
        text="💔 Sevimlilardan olib tashlash" if fav else "⭐ Sevimlilarga qo'shish",
        callback_data=f"fav:{aid}:{page}"))
    return b.as_markup()


async def send_anime(chat_id, aid, uid):
    a = await one("SELECT * FROM anime WHERE id=?", (aid,))
    if not a:
        await bot.send_message(chat_id, "❌ Bunday kodli anime topilmadi.")
        return
    await run("UPDATE anime SET views=views+1 WHERE id=?", (aid,))
    n = await scalar("SELECT COUNT(*) FROM episodes WHERE anime_id=?", (aid,))
    kb = await anime_kb(aid, uid)
    await rand_sticker(chat_id)
    details_text = caption(a, n)
    if a["poster"]:
        try:
            await bot.send_photo(chat_id, a["poster"], caption=details_text, reply_markup=kb)
            return
        except Exception as ex:
            logging.warning("poster send failed for anime %s: %s", aid, ex)
    # Poster file_id eski bot tokeniga tegishli bo'lsa ham janr/tavsif/qismlar ko'rinadi.
    await bot.send_message(chat_id, details_text, reply_markup=kb)


async def list_view(kind, page, uid):
    per = 8
    if kind == "fav":
        total = await scalar("SELECT COUNT(*) FROM favorites WHERE user_id=?", (uid,))
        rows = await fetch(
            "SELECT a.*, (SELECT COUNT(*) FROM episodes ep WHERE ep.anime_id=a.id) AS episode_count "
            "FROM anime a JOIN favorites f ON f.anime_id=a.id "
            "WHERE f.user_id=? ORDER BY f.rowid DESC LIMIT ? OFFSET ?",
            (uid, per, page * per))
        head = "⭐ <b>Sevimli animelaringiz:</b>"
        empty = "⭐ Sevimlilar ro'yxati bo'sh."
    else:
        total = await scalar("SELECT COUNT(*) FROM anime")
        rows = await fetch(
            "SELECT a.*, (SELECT COUNT(*) FROM episodes ep WHERE ep.anime_id=a.id) AS episode_count "
            "FROM anime a ORDER BY a.id DESC LIMIT ? OFFSET ?", (per, page * per))
        head = "📚 <b>Barcha animelar:</b>"
        empty = "📚 Hozircha animelar yo'q."
    if not rows:
        return empty, None

    # Janr va qism soni ro'yxatning o'zida to'liq matn ko'rinishida ko'rsatiladi.
    details = []
    b = InlineKeyboardBuilder()
    for index, r in enumerate(rows, start=page * per + 1):
        title = e(r["title"] or "Nomsiz anime")
        genre = e(r["genre"] or "Ko'rsatilmagan")
        details.append(
            f"<b>{index}. {title}</b>\n"
            f"🎭 Janr: {genre}\n"
            f"🎞 Qismlar: {r['episode_count']}"
        )
        b.button(text=f"🎬 {r['title'][:42]}", callback_data=f"an:{r['id']}")
    b.adjust(1)
    pages = (total + per - 1) // per
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"lst:{kind}:{page-1}"))
    nav.append(InlineKeyboardButton(text=f"{page+1}/{pages}", callback_data="noop"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"lst:{kind}:{page+1}"))
    b.row(*nav)
    return head + "\n\n" + "\n\n".join(details), b.as_markup()


async def not_joined(uid):
    out = []
    for c in await fetch("SELECT * FROM channels WHERE kind='force'"):
        try:
            m = await bot.get_chat_member(c["chat_id"], uid)
            if m.status in ("left", "kicked"):
                # Maxfiy guruhga qo'shilish so'rovi yuborilgan bo'lsa,
                # admin hali tasdiqlamagan bo'lsa ham obuna bajarilgan hisoblanadi.
                requested = await one(
                    "SELECT 1 FROM join_requests WHERE user_id=? AND chat_id=?",
                    (uid, c["chat_id"]))
                if not requested:
                    out.append(c)
        except Exception:
            continue
    return out


def sub_kb(missing):
    b = InlineKeyboardBuilder()
    for c in missing:
        if c["link"]:
            b.row(InlineKeyboardButton(text=f"📢 {c['title']}", url=c["link"]))
    b.row(InlineKeyboardButton(text="✅ Tekshirish", callback_data="check_sub"))
    return b.as_markup()


async def post_to_channels(aid):
    a = await one("SELECT * FROM anime WHERE id=?", (aid,))
    chans = await fetch("SELECT * FROM channels WHERE kind='post'")
    if not a:
        return 0, 0
    n = await scalar("SELECT COUNT(*) FROM episodes WHERE anime_id=?", (aid,))
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="▶️ Tomosha qilish", url=f"https://t.me/{await bot_username()}?start=anime_{aid}")]])
    ok = fail = 0
    for c in chans:
        try:
            if a["poster"]:
                try:
                    await bot.send_photo(c["chat_id"], a["poster"], caption=caption(a, n), reply_markup=kb)
                except Exception as photo_ex:
                    logging.warning("poster send failed in channel %s: %s", c["chat_id"], photo_ex)
                    await bot.send_message(c["chat_id"], caption(a, n), reply_markup=kb)
            else:
                await bot.send_message(c["chat_id"], caption(a, n), reply_markup=kb)
            ok += 1
        except Exception as ex:
            logging.warning("post fail %s: %s", c["chat_id"], ex)
            fail += 1
    return ok, fail


def interval_label(m):
    return {0: "Bir marta", 60: "Har soat", 360: "Har 6 soat",
            1440: "Har kuni", 10080: "Har hafta"}.get(m, f"Har {m} daqiqa")


def fmt_ts(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d %H:%M")


async def scheduler():
    while True:
        try:
            now = time.time()
            await generate_daily_random()
            for s in await fetch("SELECT * FROM schedules WHERE next_run<=?", (now,)):
                await post_to_channels(s["anime_id"])
                if s["interval_min"] > 0:
                    nxt = s["next_run"]
                    while nxt <= now:
                        nxt += s["interval_min"] * 60
                    await run("UPDATE schedules SET next_run=? WHERE id=?", (nxt, s["id"]))
                else:
                    await run("DELETE FROM schedules WHERE id=?", (s["id"],))
        except Exception as ex:
            logging.exception("scheduler: %s", ex)
        await asyncio.sleep(20)


# ───────────────────────── Middleware (majburiy obuna) ─────────────────────────
class SubMW(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        chat = getattr(event, "chat", None) or getattr(getattr(event, "message", None), "chat", None)
        if user is None or (chat and chat.type != "private"):
            return await handler(event, data)
        now = time.time()
        await db.execute(
            "INSERT INTO users(id,name,username,joined,last_seen) VALUES(?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, username=excluded.username, "
            "last_seen=excluded.last_seen",
            (user.id, user.full_name, user.username, now, now))
        await db.commit()
        if await is_admin(user.id):
            return await handler(event, data)
        if isinstance(event, CallbackQuery) and event.data == "check_sub":
            return await handler(event, data)
        missing = await not_joined(user.id)
        if missing:
            text = "❗️ Botdan foydalanish uchun quyidagi kanallarga obuna bo'ling:"
            if isinstance(event, CallbackQuery):
                await event.answer("Avval obuna bo'ling!", show_alert=True)
            else:
                await event.answer(text, reply_markup=sub_kb(missing))
            return
        return await handler(event, data)


dp.message.outer_middleware(SubMW())
dp.callback_query.outer_middleware(SubMW())


# ───────────────────────── Holatlar ─────────────────────────
class AddAnime(StatesGroup):
    title = State(); desc = State(); genre = State(); year = State(); language = State(); poster = State()
class AddEp(StatesGroup):
    anime = State(); files = State()
class DelAnime(StatesGroup):
    id = State()
class EditAnime(StatesGroup):
    id = State(); field = State(); value = State()
class ChanAdd(StatesGroup):
    wait = State(); link = State()
class Stick(StatesGroup):
    wait = State()
class PostNow(StatesGroup):
    anime = State()
class Sch(StatesGroup):
    anime = State(); time = State(); interval = State()
class Cast(StatesGroup):
    msg = State()
class AdmAdd(StatesGroup):
    wait = State()
class Restore(StatesGroup):
    wait = State()
class Search(StatesGroup):
    q = State()
class Code(StatesGroup):
    c = State()
class MediaCh(StatesGroup):
    wait = State()


r_menu, r_media, r_admin, r_user = Router(), Router(), Router(), Router()
r_admin.message.filter(IsAdmin())
r_admin.callback_query.filter(IsAdmin())


@r_admin.message(Restore.wait, F.document)
async def restore_db(m:Message,state:FSMContext):
    if m.from_user.id not in OWNERS:
        return await m.answer("Backupni tiklash faqat bot egasiga ruxsat etilgan.")
    doc=m.document
    if not (doc.file_name or "").lower().endswith(".db"):
        return await m.answer("Faqat .db backup faylini yuboring.")
    file=await bot.get_file(doc.file_id)
    buf=io.BytesIO(); await bot.download_file(file.file_path,buf)
    raw=buf.getvalue()
    try:
        test=sqlite3.connect(":memory:"); test.deserialize(raw)
        ok=test.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        test.close()
        if not ok: raise ValueError("integrity")
        keep = {k: await get_setting(k) for k in KEEP_SETTINGS}
        pend = [tuple(r) for r in await fetch(
            "SELECT anime_id,kind,number,file_id,ftype FROM media_pending")]
        await db.close()
        with open(DB_PATH,"wb") as f: f.write(raw)
        await init_db()
        # Backupdagi file_id lar boshqa botniki bo'lishi mumkin: media holatini noldan boshlaymiz,
        # media sozlamalari va kutayotgan (oldin kelgan) medialar esa saqlanadi.
        for k, v in keep.items():
            await set_setting(k, v)
        await run("DELETE FROM media_import")
        await run("DELETE FROM media_export")
        await run("DELETE FROM media_pending")
        for p in pend:
            await run("INSERT OR REPLACE INTO media_pending VALUES(?,?,?,?,?)", p)
        await set_setting("media_migration", "pending")
        applied = await apply_pending()
        await state.clear()
        txt = "✅ Backup tiklandi. Bot ma'lumotlari qayta yuklandi."
        if applied:
            txt += f"\n📥 Oldindan kelgan {applied} ta media o'rnatildi."
        txt += ("\n\n🖼 Video va postlar eski botniki bo'lsa, «🔁 Media ko'chirish» bo'limidan "
                "maxfiy kanal orqali o'rnating.")
        await m.answer(txt, reply_markup=admin_kb())
    except Exception:
        logging.exception("restore failed")
        try:
            await db.execute("SELECT 1")
        except Exception:
            await init_db()
        await m.answer("❌ Backup fayli yaroqsiz yoki tiklab bo'lmadi. Joriy bazani tiklashga urinish tugadi.")




# ───────────────────────── Menyu tugmalari (holatni bekor qiladi) ─────────────────────────
@r_menu.message(F.text.in_({CANCEL, DONE, A_BACK}))
async def cancel(m: Message, state: FSMContext):
    if m.text == DONE:
        await flush_eps(m.from_user.id, m.chat.id)
    else:
        EP_BUF.pop(m.from_user.id, None)
    await state.clear()
    adm = await is_admin(m.from_user.id)
    if m.text == A_BACK or not adm:
        await m.answer("🏠 Asosiy menyu", reply_markup=main_kb(adm))
    else:
        await m.answer("✅ Bajarildi." if m.text == DONE else "❌ Bekor qilindi.",
                       reply_markup=admin_kb())


@r_menu.message(F.text == B_CODE)
async def b_code(m: Message, state: FSMContext):
    await state.clear()
    await state.set_state(Code.c)
    await m.answer("🔢 Anime kodini yuboring:")


@r_menu.message(F.text == B_SEARCH)
async def b_search(m: Message, state: FSMContext):
    await state.clear()
    await state.set_state(Search.q)
    await m.answer("🔎 Anime nomini yozing:")


@r_menu.message(F.text == B_ALL)
async def b_all(m: Message, state: FSMContext):
    await state.clear()
    t, kb = await list_view("all", 0, m.from_user.id)
    await m.answer(t, reply_markup=kb)


@r_menu.message(F.text == B_FAV)
async def b_fav(m: Message, state: FSMContext):
    await state.clear()
    t, kb = await list_view("fav", 0, m.from_user.id)
    await m.answer(t, reply_markup=kb)


@r_menu.message(F.text.in_({B_ADMIN}), IsAdmin())
async def b_admin(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("🛠 Admin panel", reply_markup=admin_kb())


@r_menu.message(F.text == A_ADD, IsAdmin())
async def a_add(m: Message, state: FSMContext):
    await state.clear()
    await state.set_state(AddAnime.title)
    await m.answer("🎬 Anime nomini yuboring:", reply_markup=cancel_kb())


@r_menu.message(F.text == A_EP, IsAdmin())
async def a_ep(m: Message, state: FSMContext):
    await state.clear()
    await state.set_state(AddEp.anime)
    await m.answer("🆔 Qism qo'shiladigan anime kodini yuboring:", reply_markup=cancel_kb())


@r_menu.message(F.text == A_EDIT, IsAdmin())
async def a_edit(m: Message, state: FSMContext):
    await state.clear(); await state.set_state(EditAnime.id)
    await m.answer("✏️ Tahrirlanadigan anime kodini yuboring:", reply_markup=cancel_kb())


@r_admin.message(EditAnime.id, F.text)
async def edit_id(m: Message, state: FSMContext):
    if not m.text.isdigit() or not await one("SELECT 1 FROM anime WHERE id=?", (int(m.text),)):
        return await m.answer("Anime kodi topilmadi. Qayta yuboring:")
    await state.update_data(aid=int(m.text)); await state.set_state(EditAnime.field)
    b=InlineKeyboardBuilder()
    for key,label in [("title","Nomi"),("description","Tavsif"),("genre","Janr"),("year","Yil"),("language","Til")]:
        b.button(text=label,callback_data=f"editfield:{key}")
    b.adjust(2)
    await m.answer("Qaysi ma'lumotni o'zgartiramiz?",reply_markup=b.as_markup())


@r_admin.callback_query(EditAnime.field, F.data.startswith("editfield:"))
async def edit_field(c: CallbackQuery,state:FSMContext):
    await state.update_data(field=c.data.split(":",1)[1]); await state.set_state(EditAnime.value)
    await c.answer(); await c.message.answer("Yangi qiymatni yuboring:",reply_markup=cancel_kb())


@r_admin.message(EditAnime.value, F.text)
async def edit_value(m:Message,state:FSMContext):
    d=await state.get_data(); field=d["field"]
    if field not in {"title","description","genre","year","language"}:
        return await state.clear()
    await run(f"UPDATE anime SET {field}=? WHERE id=?",(m.text.strip(),d["aid"]))
    await state.clear(); await m.answer("✅ Anime ma'lumoti yangilandi.",reply_markup=admin_kb())


@r_menu.message(F.text == A_DEL, IsAdmin())
async def a_del(m: Message, state: FSMContext):
    await state.clear()
    await state.set_state(DelAnime.id)
    await m.answer("🗑 O'chiriladigan anime kodini yuboring:", reply_markup=cancel_kb())


async def channels_view(kind):
    rows = await fetch("SELECT * FROM channels WHERE kind=?", (kind,))
    title = "📢 Majburiy kanallar" if kind == "force" else "📣 Post kanallar"
    b = InlineKeyboardBuilder()
    for c in rows:
        b.row(InlineKeyboardButton(text=f"❌ {c['title']}", callback_data=f"chdel:{kind}:{c['chat_id']}"))
    b.row(InlineKeyboardButton(text="➕ Kanal qo'shish", callback_data=f"chadd:{kind}"))
    txt = f"<b>{title}</b>\n\n" + ("\n".join(f"• {e(c['title'])}" for c in rows) or "Hozircha yo'q.")
    return txt, b.as_markup()


@r_menu.message(F.text.in_({A_FORCE, A_POSTCH}), IsAdmin())
async def a_channels(m: Message, state: FSMContext):
    await state.clear()
    t, kb = await channels_view("force" if m.text == A_FORCE else "post")
    await m.answer(t, reply_markup=kb)


@r_menu.message(F.text == A_POST, IsAdmin())
async def a_post(m: Message, state: FSMContext):
    await state.clear()
    await state.set_state(PostNow.anime)
    await m.answer("📤 Post kanallarga yuboriladigan anime kodini yuboring:", reply_markup=cancel_kb())


async def sch_view():
    rows = await fetch("SELECT s.*, a.title FROM schedules s LEFT JOIN anime a ON a.id=s.anime_id "
                       "ORDER BY next_run")
    b = InlineKeyboardBuilder()
    lines = []
    for s in rows:
        lines.append(f"#{s['id']} • {e(s['title'])}\n   🕒 {fmt_ts(s['next_run'])} • {interval_label(s['interval_min'])}")
        b.row(InlineKeyboardButton(text=f"❌ #{s['id']} o'chirish", callback_data=f"schdel:{s['id']}"))
    b.row(InlineKeyboardButton(text="➕ Yangi reja", callback_data="schadd"))
    return "📅 <b>Rejalashtirilgan postlar</b>\n\n" + ("\n\n".join(lines) or "Hozircha yo'q."), b.as_markup()


@r_menu.message(F.text == A_SCH, IsAdmin())
async def a_sch(m: Message, state: FSMContext):
    await state.clear()
    t, kb = await sch_view()
    await m.answer(t, reply_markup=kb)


@r_menu.message(F.text == A_RANDOM, IsAdmin())
async def random_menu(m: Message, state: FSMContext):
    await state.clear()
    b = InlineKeyboardBuilder()
    for count in (4, 8, 12, 16, 20):
        b.button(text=f"Kuniga {count} ta anime", callback_data=f"randomset:{count}")
    b.button(text="O'chirish", callback_data="randomset:0")
    b.adjust(2, 2, 1)
    cfg = await one("SELECT count FROM random_config WHERE id=1")
    current = cfg["count"] if cfg else 0
    await m.answer(
        f"🎲 <b>Kunlik tasodifiy post</b>\nHozirgi sozlama: <b>{current} ta/kun</b>.\n"
        "Har bir post uchun vaqt alohida va tasodifiy tanlanadi.",
        reply_markup=b.as_markup())


@r_admin.callback_query(F.data.startswith("randomset:"))
async def random_set(c: CallbackQuery):
    count = int(c.data.split(":")[1])
    if count not in (0, 4, 8, 12, 16, 20):
        return await c.answer("Noto'g'ri tanlov", show_alert=True)
    # Faqat avtomatik tasodifiy rejalarni yangilaymiz; admin qo'shgan oddiy rejalar saqlanadi.
    await run("DELETE FROM schedules WHERE source='random'", ())
    if count == 0:
        await run("DELETE FROM random_config WHERE id=1")
        await c.answer("Kunlik avtomatik post o'chirildi", show_alert=True)
    else:
        await run(
            "INSERT INTO random_config(id,count,last_date) VALUES(1,?,'') "
            "ON CONFLICT(id) DO UPDATE SET count=excluded.count,last_date=''",
            (count,))
        await c.answer(f"Kuniga {count} ta post yoqildi. Vaqtlar tasodifiy belgilanadi.", show_alert=True)


async def generate_daily_random():
    cfg = await one("SELECT * FROM random_config WHERE id=1")
    if not cfg:
        return
    now_dt = datetime.now(TZ)
    today = now_dt.strftime("%Y-%m-%d")
    if cfg["last_date"] == today:
        return
    ids = [r[0] for r in await fetch("SELECT id FROM anime ORDER BY id")]
    if not ids:
        return

    count = int(cfg["count"])
    # Agar tanlangan son animelar sonidan ko'p bo'lsa, ro'yxat yangi aralashtirilgan
    # sikllar bilan to'ldiriladi; imkon qadar ketma-ket bir xil anime tushmaydi.
    if count <= len(ids):
        chosen = random.sample(ids, count)
    else:
        chosen = []
        while len(chosen) < count:
            pool = ids[:]
            random.shuffle(pool)
            if len(pool) > 1 and chosen and pool[0] == chosen[-1]:
                pool[0], pool[1] = pool[1], pool[0]
            chosen.extend(pool[:count - len(chosen)])

    day_start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    # 09:00 dan 22:59 gacha. Hozirgi vaqtdan kamida 2 daqiqa keyin boshlanadi.
    start_minute = max(9 * 60, int((time.time() - day_start) // 60) + 2)
    end_minute = 23 * 60
    available = list(range(start_minute, end_minute))
    # Bugun qolgan vaqt tanlangan postlar soniga yetmasa, ertangi siklni kutamiz.
    if len(available) < count:
        return
    minutes = sorted(random.sample(available, count))
    for aid, minute in zip(chosen, minutes):
        ts = day_start + minute * 60
        await run(
            "INSERT INTO schedules(anime_id,next_run,interval_min,source) VALUES(?,?,0,'random')",
            (aid, ts))
    await run("UPDATE random_config SET last_date=? WHERE id=1", (today,))


@r_menu.message(F.text == A_STICK, IsAdmin())
async def a_stick(m: Message, state: FSMContext):
    await state.clear()
    n = await scalar("SELECT COUNT(*) FROM stickers")
    b = InlineKeyboardBuilder()
    b.button(text="➕ Stiker qo'shish", callback_data="stadd")
    b.button(text="🧹 Hammasini tozalash", callback_data="stclear")
    b.adjust(1)
    await m.answer(f"🎭 Stikerlar soni: <b>{n}</b>\nBot start va anime ochilganda tasodifiy stiker yuboradi.",
                   reply_markup=b.as_markup())


@r_menu.message(F.text == A_CAST, IsAdmin())
async def a_cast(m: Message, state: FSMContext):
    await state.clear()
    await state.set_state(Cast.msg)
    await m.answer("📨 Barcha foydalanuvchilarga yuboriladigan xabarni yuboring (matn/rasm/video):",
                   reply_markup=cancel_kb())


async def admins_view():
    rows = await fetch("SELECT id FROM admins")
    b = InlineKeyboardBuilder()
    for r in rows:
        b.row(InlineKeyboardButton(text=f"❌ {r['id']}", callback_data=f"admdel:{r['id']}"))
    b.row(InlineKeyboardButton(text="➕ Admin tayinlash", callback_data="admadd"))
    txt = ("👮 <b>Adminlar</b>\n\n👑 Egalar: " + ", ".join(f"<code>{o}</code>" for o in OWNERS) +
           "\n\n" + ("\n".join(f"• <code>{r['id']}</code>" for r in rows) or "Qo'shimcha adminlar yo'q."))
    return txt, b.as_markup()


@r_menu.message(F.text == A_ADMINS, IsAdmin())
async def a_admins(m: Message, state: FSMContext):
    await state.clear()
    t, kb = await admins_view()
    await m.answer(t, reply_markup=kb)


@r_menu.message(F.text == A_BACKUP, IsAdmin())
async def make_backup(m:Message):
    await db.commit()
    # SQLite backup API produces a consistent snapshot, even while bot is running.
    target = sqlite3.connect(":memory:")
    await db.backup(target)
    raw = target.serialize(); target.close()
    await m.answer_document(BufferedInputFile(raw, filename=f"anime_backup_{datetime.now(TZ).strftime('%Y%m%d_%H%M%S')}.db"),
                            caption="📦 Ma'lumotlar bazasi backup nusxasi")


@r_menu.message(F.text == A_RESTORE, IsAdmin())
async def ask_restore(m:Message,state:FSMContext):
    await state.clear(); await state.set_state(Restore.wait)
    await m.answer("♻️ Backup .db faylini yuboring. Hozirgi baza uning bilan almashtiriladi!",reply_markup=cancel_kb())


@r_menu.message(F.text == A_STATS, IsAdmin())
async def a_stats(m: Message, state: FSMContext):
    await state.clear()
    now = time.time()
    midnight = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    top = await fetch("SELECT id,title,views FROM anime ORDER BY views DESC LIMIT 5")
    txt = (
        "📊 <b>Statistika</b>\n\n"
        f"👥 Foydalanuvchilar: <b>{await scalar('SELECT COUNT(*) FROM users')}</b>\n"
        f"🆕 Bugun qo'shilgan: <b>{await scalar('SELECT COUNT(*) FROM users WHERE joined>=?', (midnight,))}</b>\n"
        f"🟢 24 soatda faol: <b>{await scalar('SELECT COUNT(*) FROM users WHERE last_seen>=?', (now-86400,))}</b>\n\n"
        f"🎬 Animelar: <b>{await scalar('SELECT COUNT(*) FROM anime')}</b>\n"
        f"🎞 Qismlar: <b>{await scalar('SELECT COUNT(*) FROM episodes')}</b>\n"
        f"👁 Jami ko'rishlar: <b>{await scalar('SELECT SUM(views) FROM anime')}</b>\n"
        f"⭐ Sevimlilar: <b>{await scalar('SELECT COUNT(*) FROM favorites')}</b>\n\n"
        f"📢 Majburiy kanallar: <b>{await scalar('SELECT COUNT(*) FROM channels WHERE kind=?', ('force',))}</b>\n"
        f"📣 Post kanallar: <b>{await scalar('SELECT COUNT(*) FROM channels WHERE kind=?', ('post',))}</b>\n"
        f"📅 Rejalar: <b>{await scalar('SELECT COUNT(*) FROM schedules')}</b>\n"
        f"👮 Adminlar: <b>{len(OWNERS) + await scalar('SELECT COUNT(*) FROM admins')}</b>\n"
    )
    if top:
        txt += "\n🔥 <b>Top animelar:</b>\n" + "\n".join(
            f"{i}. {e(t['title'])} — {t['views']} 👁" for i, t in enumerate(top, 1))
    await m.answer(txt)


# ───────────────────────── Admin: anime qo'shish ─────────────────────────
@r_admin.message(AddAnime.title, F.text)
async def aa_title(m: Message, state: FSMContext):
    await state.update_data(title=m.text)
    await state.set_state(AddAnime.desc)
    await m.answer("📝 Tavsifini yuboring (o'tkazish uchun «-»):")


@r_admin.message(AddAnime.desc, F.text)
async def aa_desc(m: Message, state: FSMContext):
    await state.update_data(desc="" if m.text == "-" else m.text)
    await state.set_state(AddAnime.genre)
    await m.answer("🎭 Janrni yuboring (masalan: Action, Drama) yoki «-»:")


@r_admin.message(AddAnime.genre, F.text)
async def aa_genre(m: Message, state: FSMContext):
    await state.update_data(genre="" if m.text == "-" else m.text)
    await state.set_state(AddAnime.year)
    await m.answer("📅 Chiqqan yilini yuboring yoki «-»:")


async def _save_anime(m: Message, state: FSMContext, poster):
    d = await state.get_data()
    aid = await run("INSERT INTO anime(title,description,genre,poster,created,year,language) VALUES(?,?,?,?,?,?,?)",
                    (d["title"], d["desc"], d["genre"], poster, time.time(), d.get("year", ""), d.get("language", "")))
    if poster:
        await run("INSERT OR IGNORE INTO media_import VALUES(?,?,?)", (aid, "poster", 0))
    await state.clear()
    b = InlineKeyboardBuilder()
    b.button(text="🎞 Qism qo'shish", callback_data=f"epstart:{aid}")
    b.button(text="📤 Kanalga yuborish", callback_data=f"postnow:{aid}")
    b.adjust(1)
    await m.answer(f"✅ Anime qo'shildi!\n🆔 Kod: <code>{aid}</code>", reply_markup=admin_kb())
    await m.answer("Keyingi amal:", reply_markup=b.as_markup())


@r_admin.message(AddAnime.year, F.text)
async def aa_year(m: Message, state: FSMContext):
    await state.update_data(year="" if m.text.strip() == "-" else m.text.strip())
    await state.set_state(AddAnime.language)
    await m.answer("🌐 Anime tilini yuboring (Uzbek/Rus/Japon) yoki «-»:")


@r_admin.message(AddAnime.language, F.text)
async def aa_language(m: Message, state: FSMContext):
    await state.update_data(language="" if m.text.strip() == "-" else m.text.strip())
    await state.set_state(AddAnime.poster)
    await m.answer("🖼 Poster (rasm) yuboring yoki «-»:")


@r_admin.message(AddAnime.poster, F.photo)
async def aa_poster(m: Message, state: FSMContext):
    await _save_anime(m, state, m.photo[-1].file_id)


@r_admin.message(AddAnime.poster, F.text == "-")
async def aa_noposter(m: Message, state: FSMContext):
    await _save_anime(m, state, None)


# ───────────────────────── Admin: qism qo'shish ─────────────────────────
async def _start_eps(msg: Message, state: FSMContext, aid):
    a = await one("SELECT title FROM anime WHERE id=?", (aid,))
    if not a:
        await msg.answer("❌ Bunday kodli anime yo'q. Qayta yuboring:")
        return
    await state.set_state(AddEp.files)
    await state.update_data(aid=aid)
    await msg.answer(f"🎞 <b>{e(a['title'])}</b>\nQism videolarini ketma-ket yuboring.\n"
                     "Raqam avtomatik beriladi (yoki video izohiga qism raqamini yozing).\n"
                     "Tugagach «✅ Tugatish» ni bosing.", reply_markup=cancel_kb(done=True))


@r_admin.message(AddEp.anime, F.text)
async def ae_anime(m: Message, state: FSMContext):
    if not m.text.isdigit():
        return await m.answer("Faqat raqam yuboring:")
    await _start_eps(m, state, int(m.text))


EP_BUF = {}  # uid -> {"aid", "items", "last", "task"}


async def flush_eps(uid, chat_id):
    buf = EP_BUF.pop(uid, None)
    if not buf or not buf["items"]:
        return
    items = sorted(buf["items"], key=lambda x: x[0])  # Telegram message_id bo'yicha = yuborilgan tartib
    aid = buf["aid"]
    nxt = await scalar("SELECT MAX(number) FROM episodes WHERE anime_id=?", (aid,)) + 1
    nums = []
    for _, fid, ft, cap in items:
        num = int(cap.strip()) if cap and cap.strip().isdigit() else nxt
        nxt = num + 1
        await run("INSERT OR REPLACE INTO episodes(anime_id,number,file_id,ftype) VALUES(?,?,?,?)",
                  (aid, num, fid, ft))
        await run("INSERT OR IGNORE INTO media_import VALUES(?,?,?)", (aid, "ep", num))
        nums.append(num)
    if len(nums) == 1:
        await bot.send_message(chat_id, f"✅ {nums[0]}-qism qo'shildi.")
    else:
        await bot.send_message(chat_id, f"✅ {len(nums)} ta qism qo'shildi: {nums[0]}–{nums[-1]}")


async def _delayed_flush(uid, chat_id):
    while True:
        buf = EP_BUF.get(uid)
        if not buf or time.time() - buf["last"] >= 1.5:
            break
        await asyncio.sleep(0.5)
    await flush_eps(uid, chat_id)


@r_admin.message(AddEp.files, F.video | F.document)
async def ae_file(m: Message, state: FSMContext):
    aid = (await state.get_data())["aid"]
    fid, ft = (m.video.file_id, "video") if m.video else (m.document.file_id, "document")
    buf = EP_BUF.get(m.from_user.id)
    if not buf or buf["aid"] != aid:
        buf = EP_BUF[m.from_user.id] = {"aid": aid, "items": [], "last": 0, "task": None}
    buf["items"].append((m.message_id, fid, ft, m.caption))
    buf["last"] = time.time()
    if not buf["task"]:
        buf["task"] = asyncio.create_task(_delayed_flush(m.from_user.id, m.chat.id))


@r_admin.callback_query(F.data.startswith("epstart:"))
async def cb_epstart(c: CallbackQuery, state: FSMContext):
    await c.answer()
    await state.clear()
    await _start_eps(c.message, state, int(c.data.split(":")[1]))


# ───────────────────────── Admin: o'chirish / post ─────────────────────────
@r_admin.message(DelAnime.id, F.text)
async def del_anime(m: Message, state: FSMContext):
    if not m.text.isdigit():
        return await m.answer("Faqat raqam yuboring:")
    aid = int(m.text)
    if not await one("SELECT 1 FROM anime WHERE id=?", (aid,)):
        return await m.answer("❌ Topilmadi.")
    for t in ("episodes", "favorites", "schedules"):
        await run(f"DELETE FROM {t} WHERE anime_id=?", (aid,))
    await run("DELETE FROM anime WHERE id=?", (aid,))
    await state.clear()
    await m.answer("🗑 O'chirildi.", reply_markup=admin_kb())


@r_admin.message(PostNow.anime, F.text)
async def post_now(m: Message, state: FSMContext):
    if not m.text.isdigit():
        return await m.answer("Faqat raqam yuboring:")
    if not await one("SELECT 1 FROM anime WHERE id=?", (int(m.text),)):
        return await m.answer("❌ Topilmadi.")
    ok, fail = await post_to_channels(int(m.text))
    await state.clear()
    await m.answer(f"📤 Yuborildi: {ok}, xato: {fail}", reply_markup=admin_kb())


@r_admin.callback_query(F.data.startswith("postnow:"))
async def cb_postnow(c: CallbackQuery):
    ok, fail = await post_to_channels(int(c.data.split(":")[1]))
    await c.answer(f"Yuborildi: {ok}, xato: {fail}", show_alert=True)


# ───────────────────────── Admin: kanallar ─────────────────────────
@r_admin.callback_query(F.data.startswith("chadd:"))
async def cb_chadd(c: CallbackQuery, state: FSMContext):
    await c.answer()
    await state.set_state(ChanAdd.wait)
    await state.update_data(kind=c.data.split(":")[1])
    await c.message.answer("Kanal @username yoki ID (-100...) yuboring,\nyoki kanaldan biror postni shu yerga FORWARD qiling.\n"
                           "⚠️ Bot kanalda ADMIN bo'lishi shart.", reply_markup=cancel_kb())


async def _save_channel(m: Message, state: FSMContext, chat_id, title, link):
    kind = (await state.get_data())["kind"]
    await run("INSERT OR REPLACE INTO channels VALUES(?,?,?,?)", (chat_id, kind, title, link))
    await state.clear()
    await m.answer(f"✅ Qo'shildi: {e(title)}", reply_markup=admin_kb())
    t, kb = await channels_view(kind)
    await m.answer(t, reply_markup=kb)


@r_admin.message(ChanAdd.wait)
async def chan_add(m: Message, state: FSMContext):
    fo = m.forward_origin
    if fo is not None and getattr(fo, "chat", None):
        ref = fo.chat.id
    elif m.text:
        key = m.text.strip()
        ref = int(key) if key.lstrip("-").isdigit() else key
    else:
        return await m.answer("Kanal @username, ID yuboring yoki kanaldan biror postni forward qiling.")
    try:
        chat = await bot.get_chat(ref)
        me = await bot.get_chat_member(chat.id, bot.id)
        if me.status not in ("administrator", "creator"):
            return await m.answer("❌ Bot bu kanalda admin emas. Admin qiling va qayta yuboring.")
    except Exception as ex:
        return await m.answer(f"❌ Kanal topilmadi: {e(ex)}")
    if chat.username:
        return await _save_channel(m, state, chat.id, chat.title, f"https://t.me/{chat.username}")
    await state.update_data(chat_id=chat.id, title=chat.title)
    await state.set_state(ChanAdd.link)
    await m.answer("🔗 Bu maxfiy kanal. Taklif havolasini yuboring (https://t.me/+...)\n"
                   "yoki «-» yuboring (bot o'zi havola yaratadi).")


@r_admin.message(ChanAdd.link, F.text)
async def chan_link(m: Message, state: FSMContext):
    d = await state.get_data()
    link = m.text.strip()
    if link == "-":
        try:
            link = await bot.export_chat_invite_link(d["chat_id"])
        except Exception:
            link = None
    elif not link.startswith("https://t.me/"):
        return await m.answer("❌ Havola https://t.me/ bilan boshlanishi kerak.")
    await _save_channel(m, state, d["chat_id"], d["title"], link)


@r_admin.callback_query(F.data.startswith("chdel:"))
async def cb_chdel(c: CallbackQuery):
    _, kind, cid = c.data.split(":")
    await run("DELETE FROM channels WHERE chat_id=? AND kind=?", (int(cid), kind))
    await c.answer("O'chirildi")
    t, kb = await channels_view(kind)
    await c.message.edit_text(t, reply_markup=kb)


# ───────────────────────── Admin: stikerlar ─────────────────────────
@r_admin.callback_query(F.data == "stadd")
async def cb_stadd(c: CallbackQuery, state: FSMContext):
    await c.answer()
    await state.set_state(Stick.wait)
    await c.message.answer("🎭 Stikerlarni yuboring (bir nechta mumkin). Tugagach «✅ Tugatish».",
                           reply_markup=cancel_kb(done=True))


@r_admin.message(Stick.wait, F.sticker)
async def st_save(m: Message):
    await run("INSERT OR IGNORE INTO stickers(file_id) VALUES(?)", (m.sticker.file_id,))
    await m.answer("✅ Saqlandi.")


@r_admin.callback_query(F.data == "stclear")
async def cb_stclear(c: CallbackQuery):
    await run("DELETE FROM stickers")
    await c.answer("Tozalandi", show_alert=True)


# ───────────────────────── Admin: rejalashtirish ─────────────────────────
@r_admin.callback_query(F.data == "schadd")
async def cb_schadd(c: CallbackQuery, state: FSMContext):
    await c.answer()
    await state.set_state(Sch.anime)
    await c.message.answer("📅 Qaysi anime (kod)?", reply_markup=cancel_kb())


@r_admin.message(Sch.anime, F.text)
async def sch_anime(m: Message, state: FSMContext):
    if not m.text.isdigit() or not await one("SELECT 1 FROM anime WHERE id=?", (int(m.text),)):
        return await m.answer("❌ Anime topilmadi. Kodni qayta yuboring:")
    await state.update_data(aid=int(m.text))
    await state.set_state(Sch.time)
    await m.answer(f"🕒 Vaqtni yuboring ({TZ.key}):\n<code>2026-12-31 18:30</code>\nyoki «hozir»")


@r_admin.message(Sch.time, F.text)
async def sch_time(m: Message, state: FSMContext):
    txt = m.text.strip().lower()
    if txt == "hozir":
        ts = time.time() + 5
    else:
        ts = None
        for f in ("%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M"):
            try:
                ts = datetime.strptime(txt, f).replace(tzinfo=TZ).timestamp()
                break
            except ValueError:
                pass
        if ts is None:
            return await m.answer("❌ Format noto'g'ri. Masalan: <code>2026-12-31 18:30</code>")
    await state.update_data(ts=ts)
    await state.set_state(Sch.interval)
    b = InlineKeyboardBuilder()
    for mins in (0, 60, 360, 1440, 10080):
        b.button(text=interval_label(mins), callback_data=f"schint:{mins}")
    b.adjust(2)
    await m.answer("🔁 Takrorlash turi:", reply_markup=b.as_markup())


@r_admin.callback_query(Sch.interval, F.data.startswith("schint:"))
async def sch_int(c: CallbackQuery, state: FSMContext):
    d = await state.get_data()
    mins = int(c.data.split(":")[1])
    await run("INSERT INTO schedules(anime_id,next_run,interval_min) VALUES(?,?,?)",
              (d["aid"], d["ts"], mins))
    await state.clear()
    await c.answer()
    await c.message.answer(f"✅ Reja qo'shildi: {fmt_ts(d['ts'])} • {interval_label(mins)}",
                           reply_markup=admin_kb())


@r_admin.callback_query(F.data.startswith("schdel:"))
async def cb_schdel(c: CallbackQuery):
    await run("DELETE FROM schedules WHERE id=?", (int(c.data.split(":")[1]),))
    await c.answer("O'chirildi")
    t, kb = await sch_view()
    await c.message.edit_text(t, reply_markup=kb)


# ───────────────────────── Admin: xabar yuborish ─────────────────────────
@r_admin.message(Cast.msg)
async def cast_send(m: Message, state: FSMContext):
    await state.clear()
    users = await fetch("SELECT id FROM users")
    await m.answer(f"⏳ Yuborilmoqda: {len(users)} ta...", reply_markup=admin_kb())
    ok = fail = 0
    for u in users:
        try:
            await m.copy_to(u["id"])
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    await m.answer(f"📨 Tugadi. ✅ {ok} • ❌ {fail}")


# ───────────────────────── Admin: adminlar ─────────────────────────
@r_admin.callback_query(F.data == "admadd")
async def cb_admadd(c: CallbackQuery, state: FSMContext):
    if c.from_user.id not in OWNERS:
        return await c.answer("Faqat bot egasi admin tayinlay oladi", show_alert=True)
    await c.answer()
    await state.set_state(AdmAdd.wait)
    await c.message.answer("Yangi admin Telegram ID raqamini yuboring:", reply_markup=cancel_kb())


@r_admin.message(AdmAdd.wait, F.text)
async def adm_add(m: Message, state: FSMContext):
    if not m.text.strip().isdigit():
        return await m.answer("Faqat raqam yuboring:")
    await run("INSERT OR IGNORE INTO admins VALUES(?)", (int(m.text),))
    await state.clear()
    await m.answer("✅ Admin tayinlandi.", reply_markup=admin_kb())
    t, kb = await admins_view()
    await m.answer(t, reply_markup=kb)


@r_admin.callback_query(F.data.startswith("admdel:"))
async def cb_admdel(c: CallbackQuery):
    if c.from_user.id not in OWNERS:
        return await c.answer("Faqat bot egasi", show_alert=True)
    await run("DELETE FROM admins WHERE id=?", (int(c.data.split(":")[1]),))
    await c.answer("O'chirildi")
    t, kb = await admins_view()
    await c.message.edit_text(t, reply_markup=kb)


# ───────────────────────── Media ko'chirish (eski bot → maxfiy kanal → yangi bot) ─────────────────────────
# Telegram file_id faqat uni bergan botda ishlaydi, shuning uchun bazani (janr, tavsif, yil...) backup
# orqali tiklaymiz, video va posterlarni esa maxfiy kanal orqali ko'chiramiz:
#  • ESKI botda «Eksport»: har bir video/poster maxfiy kanalga yuboriladi. Izohida joylashuvi
#    (anime kodi, qism raqami, turi) yozilgan teg bo'ladi:  KIKOMEDIA|v1|ep|<anime>|<qism>|<tur>
#  • YANGI botda «Import»: bot kanal postlarini (yoki admin forward qilgan postlarni) o'qib,
#    teg bo'yicha tegishli anime/qismga O'ZINING file_id sini yozadi.
TAG_RE = re.compile(
    r"KIKOMEDIA\|v1\|(?:ep\|(?P<eaid>\d+)\|(?P<num>\d+)\|(?P<ft>video|document)"
    r"|poster\|(?P<paid>\d+))")
KEEP_SETTINGS = ("media_channel", "import_on", "import_admin")
EXPORT = {"running": False, "stop": False}
IMP_BUF = {}   # chat_id -> {"ok","pending","bad","last"}
BG_TASKS = set()


def spawn(coro):
    t = asyncio.create_task(coro)
    BG_TASKS.add(t)
    t.add_done_callback(BG_TASKS.discard)
    return t


async def get_setting(key, default=""):
    r = await one("SELECT value FROM settings WHERE key=?", (key,))
    return r[0] if r and r[0] is not None else default


async def set_setting(key, value):
    await run("INSERT INTO settings(key,value) VALUES(?,?) "
              "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def make_tag(kind, aid, num=0, ftype=""):
    if kind == "poster":
        return f"KIKOMEDIA|v1|poster|{aid}"
    return f"KIKOMEDIA|v1|ep|{aid}|{num}|{ftype}"


class MediaTag(BaseFilter):
    """Izohida KIKOMEDIA tegi bor xabarlarni ushlaydi va tegni `tag` sifatida beradi."""
    async def __call__(self, m: Message):
        if not m.caption:
            return False
        mt = TAG_RE.search(m.caption)
        return {"tag": mt.groupdict()} if mt else False


async def media_counts():
    ep_total = await scalar("SELECT COUNT(*) FROM episodes")
    ep_done = await scalar(
        "SELECT COUNT(*) FROM episodes e WHERE EXISTS(SELECT 1 FROM media_import i "
        "WHERE i.anime_id=e.anime_id AND i.kind='ep' AND i.number=e.number)")
    p_total = await scalar("SELECT COUNT(*) FROM anime WHERE poster IS NOT NULL AND poster!=''")
    p_done = await scalar(
        "SELECT COUNT(*) FROM anime a WHERE a.poster IS NOT NULL AND a.poster!='' AND "
        "EXISTS(SELECT 1 FROM media_import i WHERE i.anime_id=a.id AND i.kind='poster' AND i.number=0)")
    return ep_total, ep_done, p_total, p_done


async def media_status_text():
    et, ed, pt, pdone = await media_counts()
    pend = await scalar("SELECT COUNT(*) FROM media_pending")
    exported = await scalar("SELECT COUNT(*) FROM media_export")
    if await get_setting("media_migration") == "pending":
        lines = [f"🎞 Qismlar: <b>{ed}/{et}</b> yangi botga o'rnatilgan",
                 f"🖼 Postlar: <b>{pdone}/{pt}</b> yangi botga o'rnatilgan"]
    else:
        lines = [f"🎞 Qismlar: <b>{et}</b>", f"🖼 Postlar: <b>{pt}</b>"]
    if pend:
        lines.append(f"⏳ Kutilayotgan (anime hali bazada yo'q): <b>{pend}</b>")
    if exported:
        lines.append(f"📤 Kanalga eksport qilingan: <b>{exported}</b>")
    return "\n".join(lines)


async def media_menu_view():
    ch = await get_setting("media_channel")
    imp = await get_setting("import_on") == "1"
    mig = await get_setting("media_migration") == "pending"
    pend = await scalar("SELECT COUNT(*) FROM media_pending")
    ch_txt = "belgilanmagan"
    if ch:
        try:
            title = (await bot.get_chat(int(ch))).title or ""
        except Exception:
            title = "kanalga ulanib bo'lmadi"
        ch_txt = f"<b>{e(title)}</b> <code>{ch}</code>"
    imp_txt = "yoqilgan ✅" if imp else "o'chirilgan"
    txt = (f"🔁 <b>Media ko'chirish</b>\n\n🗄 Media kanal: {ch_txt}\n"
           f"📥 Import rejimi: <b>{imp_txt}</b>\n\n" + await media_status_text())
    if mig:
        txt += "\n\n⚠️ Backup tiklangan: video va postlar bu botga o'rnatilishi kerak."
    b = InlineKeyboardBuilder()
    b.button(text="🗄 Kanalni belgilash", callback_data="mm:ch")
    b.button(text="📤 Eksport (eski botda)", callback_data="mm:exp")
    b.button(text="📥 Importni o'chirish" if imp else "📥 Importni yoqish (yangi botda)",
             callback_data="mm:imp")
    if pend:
        b.button(text="⏳ Kutayotganlarni qo'llash", callback_data="mm:apply")
    if mig:
        b.button(text="✅ Ko'chirish kerak emas", callback_data="mm:skip")
    b.button(text="🔄 Yangilash", callback_data="mm:stat")
    b.adjust(1)
    return txt, b.as_markup()


async def _show_menu(c: CallbackQuery):
    t, kb = await media_menu_view()
    try:
        await c.message.edit_text(t, reply_markup=kb)
    except Exception:
        pass  # "message is not modified"


@r_menu.message(F.text == A_MEDIA, IsAdmin())
async def a_media(m: Message, state: FSMContext):
    await state.clear()
    t, kb = await media_menu_view()
    await m.answer(t, reply_markup=kb)


@r_admin.message(MediaCh.wait)
async def media_channel_set(m: Message, state: FSMContext):
    fo = m.forward_origin
    if fo is not None and getattr(fo, "chat", None):
        ref = fo.chat.id
    elif m.text:
        key = m.text.strip()
        ref = int(key) if key.lstrip("-").isdigit() else key
    else:
        return await m.answer("Kanal @username/ID yuboring yoki kanaldan biror postni forward qiling.")
    try:
        chat = await bot.get_chat(ref)
        me = await bot.get_chat_member(chat.id, bot.id)
        if me.status not in ("administrator", "creator"):
            return await m.answer("❌ Bot bu kanalda admin emas. Admin qiling va qayta yuboring.")
    except Exception as ex:
        return await m.answer(f"❌ Kanal topilmadi: {e(ex)}")
    await set_setting("media_channel", chat.id)
    await state.clear()
    await m.answer(f"✅ Media kanal belgilandi: {e(chat.title)}", reply_markup=admin_kb())
    t, kb = await media_menu_view()
    await m.answer(t, reply_markup=kb)


# ── Eksport (eski bot) ──
async def _retry(factory):
    for _ in range(6):
        try:
            return await factory()
        except TelegramRetryAfter as ex:
            await asyncio.sleep(ex.retry_after + 1)
    return await factory()


def _export_text(done, total, failed):
    return f"📤 Eksport: <b>{done}/{total}</b>" + (f"  •  ❌ {failed}" if failed else "")


async def export_media(chat_id, full):
    EXPORT.update(running=True, stop=False)
    prog = None
    stop_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⛔ To'xtatish", callback_data="mm:stop")]])
    try:
        ch = int(await get_setting("media_channel") or 0)
        if not ch:
            await bot.send_message(chat_id, "❌ Avval media kanalni belgilang.")
            return
        if full:
            await run("DELETE FROM media_export")
        items = []
        for a in await fetch("SELECT id,title,poster FROM anime "
                             "WHERE poster IS NOT NULL AND poster!='' ORDER BY id"):
            items.append(("poster", a["id"], 0, a["poster"], "photo", a["title"]))
        for r in await fetch("SELECT e.anime_id,e.number,e.file_id,e.ftype,a.title FROM episodes e "
                             "JOIN anime a ON a.id=e.anime_id ORDER BY e.anime_id,e.number"):
            items.append(("ep", r["anime_id"], r["number"], r["file_id"], r["ftype"], r["title"]))
        done = {(r[0], r[1], r[2]) for r in await fetch("SELECT anime_id,kind,number FROM media_export")}
        items = [i for i in items if (i[1], i[0], i[2]) not in done]
        total = len(items)
        if not total:
            await bot.send_message(chat_id, "✅ Yuboriladigan yangi media yo'q (hammasi eksport qilingan).")
            return
        prog = await bot.send_message(chat_id, _export_text(0, total, 0), reply_markup=stop_kb)
        ok, failed = 0, []
        for idx, (kind, aid, num, fid, ft, title) in enumerate(items, 1):
            if EXPORT["stop"]:
                break
            name = e((title or "")[:150])
            try:
                if kind == "poster":
                    cap = f"🖼 {name}\n{make_tag('poster', aid)}"
                    msg = await _retry(lambda: bot.send_photo(ch, fid, caption=cap))
                else:
                    tp = "video" if ft == "video" else "document"
                    cap = f"🎬 {name}\n🎞 {num}-qism\n{make_tag('ep', aid, num, tp)}"
                    send = bot.send_video if tp == "video" else bot.send_document
                    msg = await _retry(lambda: send(ch, fid, caption=cap))
                await run("INSERT OR REPLACE INTO media_export VALUES(?,?,?,?)",
                          (aid, kind, num, msg.message_id))
                ok += 1
            except Exception as ex:
                logging.warning("export fail anime=%s %s=%s: %s", aid, kind, num, ex)
                failed.append(f"#{aid} poster" if kind == "poster" else f"#{aid} {num}-qism")
            if idx % 10 == 0:
                try:
                    await prog.edit_text(_export_text(ok, total, len(failed)), reply_markup=stop_kb)
                except Exception:
                    pass
            await asyncio.sleep(1.5)
        head = "⛔ To'xtatildi" if EXPORT["stop"] else "✅ Eksport tugadi"
        txt = f"{head}: <b>{ok}/{total}</b>"
        if failed:
            txt += f"\n❌ Yuborilmadi ({len(failed)}): " + ", ".join(failed[:25])
            if len(failed) > 25:
                txt += " ..."
            txt += "\nQayta urinish uchun «Eksport → davom ettirish» ni bosing."
        else:
            txt += ("\n\n➡️ Yangi botda: backupni tiklang, shu kanalni belgilang va "
                    "«Importni yoqish» ni bosing.")
        try:
            await prog.edit_text(txt)
        except Exception:
            await bot.send_message(chat_id, txt)
    except Exception as ex:
        logging.exception("export_media")
        await bot.send_message(chat_id, f"❌ Eksportda xatolik: {e(ex)}")
    finally:
        EXPORT["running"] = False


# ── Import (yangi bot) ──
async def _install_media(kind, aid, num, fid, ftype):
    """file_id ni anime/qismga yozadi. Anime bazada bo'lmasa False qaytaradi."""
    if not await one("SELECT 1 FROM anime WHERE id=?", (aid,)):
        return False
    if kind == "poster":
        await db.execute("UPDATE anime SET poster=? WHERE id=?", (fid, aid))
    else:
        await db.execute(
            "INSERT INTO episodes(anime_id,number,file_id,ftype) VALUES(?,?,?,?) "
            "ON CONFLICT(anime_id,number) DO UPDATE SET file_id=excluded.file_id, ftype=excluded.ftype",
            (aid, num, fid, ftype))
    await db.execute("INSERT OR IGNORE INTO media_import VALUES(?,?,?)", (aid, kind, num))
    await db.commit()
    return True


async def apply_pending():
    n = 0
    for r in await fetch("SELECT * FROM media_pending"):
        if await _install_media(r["kind"], r["anime_id"], r["number"], r["file_id"], r["ftype"]):
            await run("DELETE FROM media_pending WHERE anime_id=? AND kind=? AND number=?",
                      (r["anime_id"], r["kind"], r["number"]))
            n += 1
    return n


def _imp_note(chat_id, result):
    if not chat_id:
        return
    s = IMP_BUF.get(chat_id)
    if not s:
        s = IMP_BUF[chat_id] = {"ok": 0, "pending": 0, "bad": 0, "last": 0}
        spawn(_imp_report(chat_id))
    s[result] += 1
    s["last"] = time.time()


async def _imp_report(chat_id):
    s = None
    try:
        while True:
            s = IMP_BUF.get(chat_id)
            if not s or time.time() - s["last"] >= 3:
                break
            await asyncio.sleep(1)
        s = IMP_BUF.pop(chat_id, None)
        if not s:
            return
        txt = f"📥 <b>Media import</b>: ✅ {s['ok']}"
        if s["pending"]:
            txt += f" • ⏳ {s['pending']} (anime hali yo'q — backup tiklangach o'rnatiladi)"
        if s["bad"]:
            txt += f" • ⚠️ {s['bad']} (o'qib bo'lmadi)"
        txt += "\n\n" + await media_status_text()
        if await get_setting("media_migration") == "pending":
            et, ed, pt, pdone = await media_counts()
            if ed >= et and pdone >= pt and not await scalar("SELECT COUNT(*) FROM media_pending"):
                await set_setting("media_migration", "done")
                txt += ("\n\n🎉 Hamma video va postlar yangi botga o'rnatildi! "
                        "Importni o'chirib qo'yishingiz mumkin.")
        await bot.send_message(chat_id, txt)
    except Exception:
        logging.exception("imp_report")
    finally:
        IMP_BUF.pop(chat_id, None)


async def handle_media_message(m: Message, tag: dict, notify_chat):
    if tag.get("paid"):
        kind, aid, num = "poster", int(tag["paid"]), 0
        if not m.photo:
            return _imp_note(notify_chat, "bad")
        fid, ft = m.photo[-1].file_id, "photo"
    else:
        kind, aid, num = "ep", int(tag["eaid"]), int(tag["num"])
        if m.video:
            fid, ft = m.video.file_id, "video"
        elif m.document:
            fid, ft = m.document.file_id, "document"
        else:
            return _imp_note(notify_chat, "bad")
    if await _install_media(kind, aid, num, fid, ft):
        _imp_note(notify_chat, "ok")
    else:
        # Anime hali bazada yo'q (backup tiklanmagan) — saqlab qo'yamiz, tiklangach o'zi o'rnatiladi.
        await run("INSERT OR REPLACE INTO media_pending VALUES(?,?,?,?,?)", (aid, kind, num, fid, ft))
        _imp_note(notify_chat, "pending")


@r_media.channel_post(MediaTag())
async def media_from_channel(m: Message, tag: dict):
    if await get_setting("import_on") != "1":
        return
    if str(m.chat.id) != await get_setting("media_channel"):
        return
    await handle_media_message(m, tag, int(await get_setting("import_admin") or 0))


# Zaxira yo'l: kanal postlarini botga (private chat) forward qilsa ham o'rnatiladi.
@r_media.message(StateFilter(None), F.chat.type == "private", IsAdmin(), MediaTag())
async def media_from_forward(m: Message, tag: dict):
    await handle_media_message(m, tag, m.chat.id)


# ── Menyu tugmalari ──
@r_admin.callback_query(F.data.startswith("mm:"))
async def cb_media(c: CallbackQuery, state: FSMContext):
    parts = c.data.split(":")
    act = parts[1]
    if act == "ch":
        await c.answer()
        await state.set_state(MediaCh.wait)
        await c.message.answer(
            "🗄 Maxfiy media kanalni yuboring (@username yoki -100... ID) yoki undan biror postni "
            "FORWARD qiling.\n⚠️ Eski va yangi bot — ikkalasi ham shu kanalda ADMIN bo'lishi shart.",
            reply_markup=cancel_kb())
    elif act == "exp":
        if not await get_setting("media_channel"):
            return await c.answer("Avval media kanalni belgilang", show_alert=True)
        if EXPORT["running"]:
            return await c.answer("Eksport allaqachon ketmoqda", show_alert=True)
        n_ep = await scalar("SELECT COUNT(*) FROM episodes")
        n_p = await scalar("SELECT COUNT(*) FROM anime WHERE poster IS NOT NULL AND poster!=''")
        exported = await scalar("SELECT COUNT(*) FROM media_export")
        mins = max(1, round((n_ep + n_p) * 1.6 / 60))
        b = InlineKeyboardBuilder()
        b.button(text="▶️ Davom ettirish (yuborilmaganlarni)" if exported else "▶️ Boshlash",
                 callback_data="mm:go:resume")
        if exported:
            b.button(text="🔄 Hammasini qaytadan yuborish", callback_data="mm:go:full")
        b.button(text="⬅️ Orqaga", callback_data="mm:stat")
        b.adjust(1)
        await c.answer()
        await c.message.edit_text(
            f"📤 <b>Eksport</b>\n\nJami: 🎞 {n_ep} qism, 🖼 {n_p} poster.\n"
            f"Allaqachon yuborilgan: {exported}.\n\n"
            f"Bu ESKI botda bajariladi. Taxminan {mins} daqiqa ketadi.", reply_markup=b.as_markup())
    elif act == "go":
        if EXPORT["running"]:
            return await c.answer("Eksport allaqachon ketmoqda", show_alert=True)
        EXPORT.update(running=True, stop=False)
        await c.answer("Eksport boshlandi")
        spawn(export_media(c.message.chat.id, parts[2] == "full"))
    elif act == "stop":
        EXPORT["stop"] = True
        await c.answer("To'xtatilmoqda...")
    elif act == "imp":
        if await get_setting("import_on") == "1":
            await set_setting("import_on", "0")
            await c.answer("Import o'chirildi")
        else:
            if not await get_setting("media_channel"):
                return await c.answer("Avval media kanalni belgilang", show_alert=True)
            await set_setting("import_on", "1")
            await set_setting("import_admin", c.message.chat.id)
            await c.answer("Import yoqildi. Eski botda eksportni boshlang.", show_alert=True)
        await _show_menu(c)
    elif act == "apply":
        n = await apply_pending()
        await c.answer(f"O'rnatildi: {n}", show_alert=True)
        await _show_menu(c)
    elif act == "skip":
        await set_setting("media_migration", "done")
        await c.answer("Belgilandi")
        await _show_menu(c)
    else:  # stat
        await c.answer()
        await _show_menu(c)


# ───────────────────────── Maxfiy guruh join request ─────────────────────────
@r_user.chat_join_request()
async def save_join_request(event: ChatJoinRequest):
    """Saqlangan majburiy kanal/guruhga yuborilgan so'rovni obuna deb hisoblash."""
    channel = await one(
        "SELECT 1 FROM channels WHERE chat_id=? AND kind='force'",
        (event.chat.id,))
    if not channel:
        return
    await run(
        "INSERT OR REPLACE INTO join_requests(user_id, chat_id, requested) VALUES(?,?,?)",
        (event.from_user.id, event.chat.id, time.time()))
    logging.info("Join request saved: user=%s chat=%s", event.from_user.id, event.chat.id)


# ───────────────────────── Foydalanuvchi ─────────────────────────
@r_user.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    adm = await is_admin(m.from_user.id)
    await rand_sticker(m.chat.id)
    await m.answer(f"👋 Salom, <b>{e(m.from_user.first_name)}</b>!\n"
                   "🎌 Anime botiga xush kelibsiz. Quyidagi menyudan tanlang:",
                   reply_markup=main_kb(adm))
    parts = m.text.split(maxsplit=1)
    if len(parts) > 1 and parts[1].startswith("anime_") and parts[1][6:].isdigit():
        await send_anime(m.chat.id, int(parts[1][6:]), m.from_user.id)


@r_user.callback_query(F.data == "check_sub")
async def check_sub(c: CallbackQuery):
    missing = await not_joined(c.from_user.id)
    if missing:
        return await c.answer("❌ Hali hamma kanalga obuna bo'lmadingiz!", show_alert=True)
    await c.answer("✅ Rahmat!")
    try:
        await c.message.delete()
    except Exception:
        pass
    await c.message.answer("✅ Obuna tasdiqlandi!", reply_markup=main_kb(await is_admin(c.from_user.id)))


@r_user.callback_query(F.data == "noop")
async def noop(c: CallbackQuery):
    await c.answer()


@r_user.callback_query(F.data.startswith("an:"))
async def cb_anime(c: CallbackQuery):
    await c.answer()
    await send_anime(c.message.chat.id, int(c.data.split(":")[1]), c.from_user.id)


@r_user.callback_query(F.data.startswith("lst:"))
async def cb_list(c: CallbackQuery):
    _, kind, page = c.data.split(":")
    t, kb = await list_view(kind, int(page), c.from_user.id)
    await c.answer()
    await c.message.edit_text(t, reply_markup=kb)


@r_user.callback_query(F.data.startswith("epp:"))
async def cb_epp(c: CallbackQuery):
    _, aid, page = c.data.split(":")
    await c.message.edit_reply_markup(reply_markup=await anime_kb(int(aid), c.from_user.id, int(page)))
    await c.answer()


@r_user.callback_query(F.data.startswith("fav:"))
async def cb_fav(c: CallbackQuery):
    _, aid, page = c.data.split(":")
    aid = int(aid)
    if await one("SELECT 1 FROM favorites WHERE user_id=? AND anime_id=?", (c.from_user.id, aid)):
        await run("DELETE FROM favorites WHERE user_id=? AND anime_id=?", (c.from_user.id, aid))
        await c.answer("💔 Sevimlilardan olib tashlandi")
    else:
        await run("INSERT INTO favorites VALUES(?,?)", (c.from_user.id, aid))
        await c.answer("⭐ Sevimlilarga qo'shildi")
    await c.message.edit_reply_markup(reply_markup=await anime_kb(aid, c.from_user.id, int(page)))


@r_user.callback_query(F.data.startswith("ep:"))
async def cb_ep(c: CallbackQuery):
    _, aid, num = c.data.split(":")
    aid, num = int(aid), int(num)
    ep = await one("SELECT * FROM episodes WHERE anime_id=? AND number=?", (aid, num))
    a = await one("SELECT title FROM anime WHERE id=?", (aid,))
    if not ep or not a:
        return await c.answer("Topilmadi", show_alert=True)
    await c.answer()
    b = InlineKeyboardBuilder()
    nav = []
    if await one("SELECT 1 FROM episodes WHERE anime_id=? AND number=?", (aid, num - 1)):
        nav.append(InlineKeyboardButton(text="⏮ Oldingi", callback_data=f"ep:{aid}:{num-1}"))
    if await one("SELECT 1 FROM episodes WHERE anime_id=? AND number=?", (aid, num + 1)):
        nav.append(InlineKeyboardButton(text="Keyingi ⏭", callback_data=f"ep:{aid}:{num+1}"))
    if nav:
        b.row(*nav)
    cap = f"🎬 <b>{e(a['title'])}</b>\n🎞 {num}-qism"
    send = bot.send_video if ep["ftype"] == "video" else bot.send_document
    try:
        await send(c.message.chat.id, ep["file_id"], caption=cap, reply_markup=b.as_markup(),
                   protect_content=False)
    except Exception as ex:
        logging.exception("episode send failed: anime=%s episode=%s", aid, num)
        await bot.send_message(
            c.message.chat.id,
            "⚠️ Bu qism videosini yuborib bo'lmadi. Agar yangi bot uchun yangi token ishlatayotgan bo'lsangiz, eski botning Telegram file_id si yangi botda ishlamasligi mumkin. "
            "Videoni yangi botga qayta yuklash kerak.\n\n"
            f"Texnik xabar: {e(str(ex)[:300])}"
        )


async def _by_code(m: Message, code: str):
    await send_anime(m.chat.id, int(code), m.from_user.id)


async def _search(m: Message, q: str):
    rows = await fetch("SELECT id,title FROM anime WHERE title LIKE ? ORDER BY title LIMIT 30",
                       (f"%{q}%",))
    if not rows:
        return await m.answer("😕 Hech narsa topilmadi.")
    b = InlineKeyboardBuilder()
    for r in rows:
        b.button(text=f"🎬 {r['title'][:38]} • {r['id']}", callback_data=f"an:{r['id']}")
    b.adjust(1)
    await m.answer(f"🔎 Natijalar: {len(rows)} ta", reply_markup=b.as_markup())


@r_user.message(Code.c, F.text)
async def st_code(m: Message, state: FSMContext):
    if not m.text.strip().isdigit():
        return await m.answer("🔢 Faqat raqam (kod) yuboring:")
    await state.clear()
    await _by_code(m, m.text.strip())


@r_user.message(Search.q, F.text)
async def st_search(m: Message, state: FSMContext):
    await state.clear()
    await _search(m, m.text.strip())


@r_user.message(StateFilter(None), F.text, ~F.text.startswith("/"))
async def fallback(m: Message):
    t = m.text.strip()
    if t.isdigit():
        await _by_code(m, t)
    else:
        await _search(m, t)


# ───────────────────────── Ishga tushirish (Render) ─────────────────────────
async def start_web():
    app = web.Application()
    app.router.add_get("/", lambda r: web.Response(text="Anime bot ishlayapti ✅"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000"))).start()


async def main():
    if not TOKEN:
        raise SystemExit("BOT_TOKEN o'rnatilmagan!")
    await init_db()
    dp.include_routers(r_menu, r_media, r_admin, r_user)
    await start_web()
    asyncio.create_task(scheduler())
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
