import aiosqlite
import time
DB_PATH = "casino.db"

DB_FILE = "casino.db"

async def init_db():
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                balance INTEGER DEFAULT 500,
                last_daily INTEGER DEFAULT 0,
                pet TEXT DEFAULT 'none'
            )
        """)
        try:
            await db.execute("ALTER TABLE users ADD COLUMN pet TEXT DEFAULT 'none'")
        except Exception:
            pass

        await db.execute("""
            CREATE TABLE IF NOT EXISTS lottery (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER
            )
        """)
        await db.commit()

async def get_user(user_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute("SELECT balance, last_daily, pet FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            if row is None:
                await db.execute("INSERT OR IGNORE INTO users (user_id, balance, last_daily, pet) VALUES (?, 500, 0, 'none')", (user_id,))
                await db.commit()
                return {"balance": 500, "last_daily": 0, "pet": "none"}
            return {"balance": row[0], "last_daily": row[1], "pet": row[2] or "none"}

async def update_balance(user_id: int, amount: int):
    await get_user(user_id)
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, user_id))
        await db.commit()

async def set_pet(user_id: int, pet_id: str):
    await get_user(user_id)
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("UPDATE users SET pet = ? WHERE user_id = ?", (pet_id, user_id))
        await db.commit()

async def claim_daily(user_id: int):
    user = await get_user(user_id)
    now = int(time.time())
    cooldown = 86400
    if now - user["last_daily"] >= cooldown:
        reward = 250
        async with aiosqlite.connect(DB_FILE) as db:
           cursor = await db.execute("UPDATE users SET balance = balance + ?, last_daily = ? WHERE user_id = ? AND last_daily <= ?", (reward, now, user_id, now - cooldown))
           await db.commit()
           if cursor.rowcount == 1:
            return True, reward
        return False, cooldown 
    return False, cooldown - (now - user["last_daily"])

async def get_top_users(limit: int = 10):
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute("SELECT user_id, balance, pet FROM users ORDER BY balance DESC LIMIT ?", (limit,)) as cursor:
            return await cursor.fetchall()

async def transfer_balance(sender_id: int, receiver_id: int, amount: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("UPDATE users SET balance = balance - ? WHERE user_id = ?", (amount, sender_id))
        await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, receiver_id))
        await db.commit()

# --- LOTTERY FUNCTIONS ---

async def add_lottery_tickets(user_id: int, count: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.executemany("INSERT INTO lottery (user_id) VALUES (?)", [(user_id,) for _ in range(count)])
        await db.commit()

async def get_lottery_tickets():
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute("SELECT user_id FROM lottery") as cursor:
            rows = await cursor.fetchall()
            return [r[0] for r in rows]

async def clear_lottery():
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM lottery")
        await db.commit()

async def init_meta_table():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        await db.commit()

async def get_meta(key: str):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT value FROM bot_meta WHERE key = ?", (key,)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else None

async def set_meta(key: str, value: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO bot_meta (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, str(value)),
        )
        await db.commit() 

async def get_top_users(limit: int = 10):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id, balance, pet FROM users ORDER BY balance DESC LIMIT ?",
            (limit,),
        ) as cursor:
            return await cursor.fetchall()

async def take_chips(user_id: int, amount: int):
    await get_user(user_id)
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "UPDATE users SET balance = balance - ? WHERE user_id = ? AND balance >= ?",
            (amount, user_id, amount)
        )
        await db.commit()
        return cursor.rowcount == 1 # Returns True if the update was successful, False otherwise

    async def claim_work(user_id: int, now: int, cooldown: int):
        async with aiosqlite.connect(DB_PATH) as db:
            cursor = await db.execute(
            "INSERT INTO bot_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value "
            "WHERE CAST(bot_meta.value AS INTEGER) <= ?",
            (f"work_last_{user_id}", str(now), now - cooldown)
        )
        await db.commit()
        return cursor.rowcount == 1 