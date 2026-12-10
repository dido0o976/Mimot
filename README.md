# Kiko — World Anime Telegram Bot

## ZIP tarkibi
- `bot.py` — to'liq bot kodi.
- `requirements.txt` — kerakli Python kutubxonalari.
- `.env.example` — muhit o'zgaruvchilari namunasi.
- `render.yaml` — Render Web Service sozlamasi.

## Anime ro'yxati va tafsilotlari
`Barcha animelar` va `Sevimlilar` ro'yxatlarida anime nomi, to'liq janri va qismlar soni ko'rinadi. Anime ochilganda tavsif, kod, janr, yil, til, ko'rishlar va qism tugmalari chiqadi. Poster yuborilmasa ham matnli tafsilotlar ko'rsatiladi.

## Eski botdan yangi botga ko'chirish (YANGI)
Telegram `file_id` faqat uni bergan botda ishlaydi. Shuning uchun:
- **Janr, tavsif, yil, til, qismlar ro'yxati va h.k.** — oddiy backup orqali tiklanadi.
- **Video va posterlar** — maxfiy kanal orqali ko'chiriladi. Eski bot ularni kanalga joylashuvi (anime kodi, qism raqami) bilan yuboradi, yangi bot ularni o'qib o'zining `file_id` si bilan o'rnatadi.

Bir xil `bot.py` ikkala botda ham ishlatiladi.

### Qadamlar
1. Maxfiy kanal yarating va **ikkala botni ham** shu kanalga ADMIN qiling.
2. **Eski botda** (shu yangi `bot.py` bilan, eski token va eski baza): `🛠 Admin panel → 📦 Backup yaratish` — `.db` faylni saqlang.
3. Eski botda: `🔁 Media ko'chirish → 🗄 Kanalni belgilash` (kanalni yuboring yoki undan post forward qiling) → `📤 Eksport → ▶️ Boshlash`. Bot barcha video va posterlarni kanalga yuboradi (progress ko'rinadi, to'xtatish va davom ettirish mumkin).
4. **Yangi botda** (yangi token): `♻️ Backup tiklash` — `.db` faylni yuboring (faqat bot egasi).
5. Yangi botda: `🔁 Media ko'chirish → 🗄 Kanalni belgilash` (shu kanal) → `📥 Importni yoqish`.
6. Eksport paytida yoki undan keyin yangi bot media'larni avtomatik o'rnatadi. Holat `🔁 Media ko'chirish` menyusida ko'rinadi (masalan `🎞 Qismlar: 147/147`). Hammasi tayyor bo'lganda bot xabar beradi.

### Muhim eslatmalar
- Tartib muhim emas: agar media backup tiklanishidan oldin kelsa, bot uni saqlab turadi va backup tiklangach o'zi o'rnatadi.
- Yangi bot importni faqat **yoqilgan** bo'lsa va kanal **belgilangan** bo'lsa qabul qiladi.
- Zaxira yo'l: yangi bot import paytida o'chiq bo'lgan bo'lsa, kanaldagi postlarni (Ctrl+A → Forward) yangi botning shaxsiy chatiga forward qiling — admin forward qilgan postlar ham o'rnatiladi.
- Kanal postlari izohidagi `KIKOMEDIA|v1|...` qatorini o'chirmang — joylashuv shu qatordan o'qiladi.
- Ko'chirish tugagach kanaldagi postlarni xohlasangiz o'chirib tashlashingiz mumkin (lekin kerak bo'lib qolishi mumkin, shoshilmang).
- Backup `.db` fayli Python 3.11+ talab qiladi.

## Tasodifiy post
Admin panel → `🎲 Kunlik tasodifiy post`: 4, 8, 12, 16 yoki 20 ta anime/kun. Har bir post uchun 09:00–22:59 oralig'ida alohida, takrorlanmaydigan vaqt tanlanadi.

## Render
Build: `pip install -r requirements.txt`
Start: `python bot.py`

Environment Variables:
- `BOT_TOKEN` — BotFather tokeni.
- `ADMIN_IDS` — bot egasining Telegram ID raqami.
- `DB_PATH` — `bot.db`.
- `TIMEZONE` — `Asia/Tashkent`.

Botni majburiy guruh va post kanaliga kerakli admin huquqlari bilan qo'shing. Join requestlarni olish uchun bot maxfiy guruhda administrator bo'lishi va taklif so'rovlarini boshqarish huquqiga ega bo'lishi kerak. Render Free uxlab qolishi mumkin va mahalliy SQLite fayli deploy/restartda yo'qolishi mumkin; admin paneldan backup olib saqlang.
