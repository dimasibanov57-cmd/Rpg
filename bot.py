# bot.py — RPG-бот для Telegram в одном файле
import asyncio
import os
import random
import aiosqlite
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.enums import ParseMode

# ============ НАСТРОЙКИ ============

TOKEN = "8565646971:AAHqZteB3qM3aAjlF-nDKgriGr429XdY0Vc"  # ← ПЕРЕВЫПУСТИТЕ В @BotFather!
DB_PATH = "rpg.db"

CLASSES = {
    "warrior": {"name": "Воин",      "hp": 120, "str": 8, "agi": 4, "int": 3, "icon": "⚔️"},
    "rogue":   {"name": "Разбойник", "hp": 90,  "str": 4, "agi": 8, "int": 4, "icon": "🗡️"},
    "mage":    {"name": "Маг",       "hp": 80,  "str": 3, "agi": 4, "int": 9, "icon": "🔮"},
}

MONSTERS = {
    1: [{"name": "Крыса",  "hp": 25, "atk": 4,  "def": 1, "xp": 8,  "gold": 5},
        {"name": "Гоблин", "hp": 35, "atk": 6,  "def": 2, "xp": 12, "gold": 9}],
    2: [{"name": "Скелет", "hp": 55, "atk": 9,  "def": 4, "xp": 20, "gold": 15},
        {"name": "Орк",    "hp": 70, "atk": 12, "def": 5, "xp": 28, "gold": 22}],
    3: [{"name": "Тролль",     "hp": 110, "atk": 16, "def": 8, "xp": 45, "gold": 40},
        {"name": "Тёмный маг", "hp": 90,  "atk": 20, "def": 6, "xp": 55, "gold": 50}],
}

LOCATIONS = {1: "🌲 Тёмный лес", 2: "🏚️ Заброшенные руины", 3: "🔥 Пещеры дракона"}
LOCATION_UNLOCK = {1: 1, 2: 3, 3: 6}

ITEMS = {
    "potion": {"name": "Зелье лечения", "type": "heal",   "value": 40, "price": 20},
    "sword":  {"name": "Стальной меч",  "type": "weapon", "atk": 5,    "price": 60},
    "armor":  {"name": "Кожаный доспех","type": "armor",  "def": 3,    "price": 50},
}

def xp_to_next(level): return 50 * level * level
def calc_damage(atk, defense): return max(1, atk - defense // 2)

# ============ БАЗА ДАННЫХ ============

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript("""
        CREATE TABLE IF NOT EXISTS players (
            user_id INTEGER PRIMARY KEY,
            name TEXT, class TEXT,
            level INTEGER DEFAULT 1, xp INTEGER DEFAULT 0,
            hp INTEGER, max_hp INTEGER,
            str INTEGER, agi INTEGER, int_ INTEGER,
            gold INTEGER DEFAULT 10,
            location INTEGER DEFAULT 1,
            weapon TEXT, armor TEXT
        );
        CREATE TABLE IF NOT EXISTS inventory (
            user_id INTEGER, item_id TEXT, qty INTEGER DEFAULT 1,
            PRIMARY KEY (user_id, item_id)
        );
        """)
        await db.commit()

async def get_player(uid):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM players WHERE user_id=?", (uid,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

async def create_player(uid, name, cls_key):
    c = CLASSES[cls_key]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO players (user_id,name,class,hp,max_hp,str,agi,int_) VALUES (?,?,?,?,?,?,?,?)",
            (uid, name, cls_key, c["hp"], c["hp"], c["str"], c["agi"], c["int"]))
        await db.commit()

async def update_player(uid, **fields):
    if not fields: return
    keys = ", ".join(f"{k}=?" for k in fields)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE players SET {keys} WHERE user_id=?",
                         (*fields.values(), uid))
        await db.commit()

async def add_item(uid, item_id, qty=1):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO inventory (user_id,item_id,qty) VALUES (?,?,?)
            ON CONFLICT(user_id,item_id) DO UPDATE SET qty=qty+?
        """, (uid, item_id, qty, qty))
        await db.commit()

async def remove_item(uid, item_id, qty=1):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT qty FROM inventory WHERE user_id=? AND item_id=?",
                              (uid, item_id)) as cur:
            row = await cur.fetchone()
        if not row or row[0] < qty:
            return False
        if row[0] == qty:
            await db.execute("DELETE FROM inventory WHERE user_id=? AND item_id=?", (uid, item_id))
        else:
            await db.execute("UPDATE inventory SET qty=qty-? WHERE user_id=? AND item_id=?",
                             (qty, uid, item_id))
        await db.commit()
        return True

async def get_inventory(uid):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT item_id,qty FROM inventory WHERE user_id=?", (uid,)) as cur:
            return await cur.fetchall()

# ============ ИГРОВАЯ ЛОГИКА ============

active_battles: dict[int, dict] = {}

def player_stats(p):
    atk = p["str"] + (ITEMS[p["weapon"]]["atk"] if p["weapon"] else 0)
    defense = p["agi"] // 2 + (ITEMS[p["armor"]]["def"] if p["armor"] else 0)
    return {"atk": atk, "def": defense}

def describe_player(p):
    s = player_stats(p)
    return (
        f"👤 <b>{p['name']}</b> — {CLASSES[p['class']]['icon']} {CLASSES[p['class']]['name']}\n"
        f"Уровень: <b>{p['level']}</b>  (XP: {p['xp']}/{xp_to_next(p['level'])})\n"
        f"❤️ HP: {p['hp']}/{p['max_hp']}\n"
        f"⚔️ Атака: {s['atk']}   🛡️ Защита: {s['def']}\n"
        f"💰 Золото: {p['gold']}\n"
        f"📍 {LOCATIONS[p['location']]}"
    )

def spawn_monster(location):
    return random.choice(MONSTERS[location]).copy()

def fight_round(player, monster):
    s = player_stats(player)
    log = []
    dmg = calc_damage(s["atk"] + random.randint(0, 2), monster["def"])
    monster["hp"] -= dmg
    log.append(f"Ты наносишь <b>{dmg}</b> урона {monster['name']}.")
    if monster["hp"] <= 0:
        return log, player["hp"], 0
    mdmg = calc_damage(monster["atk"] + random.randint(0, 2), s["def"])
    player["hp"] -= mdmg
    log.append(f"{monster['name']} бьёт тебя на <b>{mdmg}</b>.")
    return log, player["hp"], monster["hp"]

def level_up_if_needed(p):
    msg = ""
    while p["xp"] >= xp_to_next(p["level"]):
        p["xp"] -= xp_to_next(p["level"])
        p["level"] += 1
        p["max_hp"] += 15
        p["hp"] = p["max_hp"]
        p["str"] += 2; p["agi"] += 2; p["int_"] += 2
        msg += f"\n🎉 <b>Уровень {p['level']}!</b> HP восстановлено."
    return p, msg

# ============ КЛАВИАТУРЫ ============

def kb_main():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🧭 Исследовать", callback_data="explore")],
        [InlineKeyboardButton(text="👤 Профиль", callback_data="profile"),
         InlineKeyboardButton(text="🎒 Инвентарь", callback_data="inv")],
        [InlineKeyboardButton(text="🗺️ Локация", callback_data="loc")],
        [InlineKeyboardButton(text="🛒 Магазин", callback_data="shop")],
    ])

def kb_classes():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"{c['icon']} {c['name']} (HP {c['hp']}, STR {c['str']}, AGI {c['agi']}, INT {c['int']})",
            callback_data=f"class:{k}")]
        for k, c in CLASSES.items()
    ])

def kb_battle():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚔️ Атаковать", callback_data="battle:atk"),
         InlineKeyboardButton(text="🧪 Зелье", callback_data="battle:potion")],
        [InlineKeyboardButton(text="🏃 Бежать", callback_data="battle:flee")],
    ])

# ============ ХЕНДЛЕРЫ ============

dp = Dispatcher()
bot = Bot(token=TOKEN, parse_mode=ParseMode.HTML)

@dp.message(CommandStart())
async def cmd_start(message: Message):
    p = await get_player(message.from_user.id)
    if p:
        await message.answer("С возвращением, странник!\n\n" + describe_player(p), reply_markup=kb_main())
    else:
        await message.answer("⚔️ <b>Добро пожаловать в RPG!</b>\n\nВыбери класс:",
                             reply_markup=kb_classes())

@dp.callback_query(F.data.startswith("class:"))
async def on_class(cb: CallbackQuery):
    cid = cb.data.split(":")[1]
    name = cb.from_user.first_name or "Странник"
    await create_player(cb.from_user.id, name, cid)
    p = await get_player(cb.from_user.id)
    await cb.message.edit_text(
        f"Готово! Ты — {CLASSES[cid]['icon']} <b>{CLASSES[cid]['name']}</b>.\n\n" + describe_player(p),
        reply_markup=kb_main())
    await cb.answer()

@dp.callback_query(F.data == "profile")
async def on_profile(cb: CallbackQuery):
    p = await get_player(cb.from_user.id)
    if not p: return await cb.answer("Сначала /start")
    await cb.message.answer(describe_player(p))
    await cb.answer()

@dp.callback_query(F.data == "inv")
async def on_inv(cb: CallbackQuery):
    items = await get_inventory(cb.from_user.id)
    if not items:
        text = "🎒 Инвентарь пуст."
    else:
        text = "🎒 <b>Инвентарь:</b>\n" + "\n".join(
            f"• {ITEMS[i]['name']} × {q}" for i, q in items)
    await cb.message.answer(text)
    await cb.answer()

@dp.callback_query(F.data == "loc")
async def on_loc(cb: CallbackQuery):
    p = await get_player(cb.from_user.id)
    if not p: return await cb.answer("Сначала /start")
    buttons = []
    for lvl, name in LOCATIONS.items():
        locked = p["level"] < LOCATION_UNLOCK[lvl]
        label = f"{'🔒 ' if locked else ''}{name}"
        buttons.append([InlineKeyboardButton(
            text=label, callback_data=f"goto:{lvl}" if not locked else "noop")])
    await cb.message.answer("Выбери локацию:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    await cb.answer()

@dp.callback_query(F.data.startswith("goto:"))
async def on_goto(cb: CallbackQuery):
    lvl = int(cb.data.split(":")[1])
    await update_player(cb.from_user.id, location=lvl)
    await cb.message.answer(f"📍 Ты прибыл в {LOCATIONS[lvl]}.")
    await cb.answer()

@dp.callback_query(F.data == "noop")
async def on_noop(cb: CallbackQuery):
    await cb.answer("Локация ещё закрыта — нужен уровень.")

@dp.callback_query(F.data == "explore")
async def on_explore(cb: CallbackQuery):
    p = await get_player(cb.from_user.id)
    if not p: return await cb.answer("Сначала /start")
    if p["hp"] <= 0:
        await cb.message.answer("❤️ Ты при смерти! Отдохни: /heal")
        return await cb.answer()

    roll = random.random()
    if roll < 0.15:
        gold = random.randint(5, 15) * p["location"]
        await update_player(cb.from_user.id, gold=p["gold"] + gold)
        await cb.message.answer(f"💰 Ты нашёл сундук с <b>{gold}</b> золотом!")
        return await cb.answer()
    if roll < 0.30:
        item_id = random.choice(list(ITEMS.keys()))
        await add_item(cb.from_user.id, item_id, 1)
        await cb.message.answer(f"🎁 Ты нашёл: <b>{ITEMS[item_id]['name']}</b>!")
        return await cb.answer()

    monster = spawn_monster(p["location"])
    active_battles[cb.from_user.id] = {"monster": monster}
    await cb.message.answer(
        f"⚔️ На тебя напал <b>{monster['name']}</b>!\n❤️ HP монстра: {monster['hp']}",
        reply_markup=kb_battle())
    await cb.answer()

@dp.callback_query(F.data == "battle:atk")
async def on_atk(cb: CallbackQuery):
    battle = active_battles.get(cb.from_user.id)
    if not battle:
        return await cb.answer("Бой уже закончен.")
    p = await get_player(cb.from_user.id)
    monster = battle["monster"]

    log, new_hp, mon_hp = fight_round(p, monster)
    monster["hp"] = mon_hp
    text = "\n".join(log)

    if mon_hp <= 0:
        del active_battles[cb.from_user.id]
        p["xp"] += monster["xp"]
        p["gold"] += monster["gold"]
        p, lvl_msg = level_up_if_needed(p)
        await update_player(cb.from_user.id, xp=p["xp"], gold=p["gold"],
                            level=p["level"], max_hp=p["max_hp"], hp=p["hp"],
                            str=p["str"], agi=p["agi"], int_=p["int_"])
        await cb.message.edit_text(
            text + f"\n\n🏆 <b>Победа!</b> +{monster['xp']} XP, +{monster['gold']} золота" + lvl_msg)
        return await cb.answer()

    if new_hp <= 0:
        del active_battles[cb.from_user.id]
        await update_player(cb.from_user.id, hp=0)
        await cb.message.edit_text(text + "\n\n💀 Ты проиграл. Отдохни: /heal")
        return await cb.answer()

    await update_player(cb.from_user.id, hp=new_hp)
    await cb.message.edit_text(
        text + f"\n\n❤️ Твоё HP: {new_hp}/{p['max_hp']}  |  👹 HP врага: {mon_hp}",
        reply_markup=kb_battle())
    await cb.answer()

@dp.callback_query(F.data == "battle:potion")
async def on_battle_potion(cb: CallbackQuery):
    battle = active_battles.get(cb.from_user.id)
    if not battle:
        return await cb.answer("Боя нет.")
    p = await get_player(cb.from_user.id)
    if not await remove_item(cb.from_user.id, "potion", 1):
        return await cb.answer("Нет зелий!", show_alert=True)
    heal = ITEMS["potion"]["value"]
    new_hp = min(p["max_hp"], p["hp"] + heal)
    await update_player(cb.from_user.id, hp=new_hp)
    await cb.message.edit_text(
        f"🧪 Ты выпил зелье и восстановил {heal} HP.\n❤️ HP: {new_hp}/{p['max_hp']}",
        reply_markup=kb_battle())
    await cb.answer()

@dp.callback_query(F.data == "battle:flee")
async def on_flee(cb: CallbackQuery):
    if cb.from_user.id in active_battles:
        del active_battles[cb.from_user.id]
        await cb.message.edit_text("🏃 Ты сбежал с поля боя.")
    await cb.answer()

@dp.message(Command("heal"))
async def cmd_heal(message: Message):
    p = await get_player(message.from_user.id)
    if not p: return await message.answer("Сначала /start")
    if p["hp"] >= p["max_hp"]:
        return await message.answer("❤️ Ты и так полон сил.")
    await update_player(message.from_user.id, hp=p["max_hp"])
    await message.answer("😴 Ты отдохнул. HP восстановлено.")

@dp.callback_query(F.data == "shop")
async def on_shop(cb: CallbackQuery):
    buttons = []
    for item_id, item in ITEMS.items():
        buttons.append([InlineKeyboardButton(
            text=f"{item['name']} — {item['price']} 💰",
            callback_data=f"buy:{item_id}")])
    await cb.message.answer("🛒 <b>Магазин</b>\nВыбери товар:",
                            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    await cb.answer()

@dp.callback_query(F.data.startswith("buy:"))
async def on_buy(cb: CallbackQuery):
    item_id = cb.data.split(":")[1]
    item = ITEMS[item_id]
    p = await get_player(cb.from_user.id)
    if not p: return await cb.answer("Сначала /start")
    if p["gold"] < item["price"]:
        return await cb.answer("Недостаточно золота!", show_alert=True)
    await update_player(cb.from_user.id, gold=p["gold"] - item["price"])
    if item["type"] == "weapon":
        await update_player(cb.from_user.id, weapon=item_id)
        await cb.message.answer(f"⚔️ Ты экипировал <b>{item['name']}</b>.")
    elif item["type"] == "armor":
        await update_player(cb.from_user.id, armor=item_id)
        await cb.message.answer(f"🛡️ Ты надел <b>{item['name']}</b>.")
    else:
        await add_item(cb.from_user.id, item_id, 1)
        await cb.message.answer(f"🎒 Куплено: <b>{item['name']}</b> (в инвентарь).")
    await cb.answer()

# ============ ЗАПУСК ============

async def main():
    await init_db()
    print("Бот запущен")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
