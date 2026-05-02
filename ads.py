# index.py - Complete Telegram Earning Bot with WebApp

import asyncio
import sqlite3
import json
import random
import hashlib
import hmac
import urllib.parse
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher, types, F
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    WebAppInfo, InputMediaPhoto, FSInputFile, LabeledPrice, PreCheckoutQuery
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiohttp import ClientSession
import aiohttp

# ==================== CONFIGURATION ====================
BOT_TOKEN = "8746842262:AAFvCrbbGShj2dKL4lpbj_827k4XqQsjVh4"
ADMIN_ID = "8502686983"  # Replace with your Telegram ID
SHORTLINK_API = "53cd626625f31ce20cd3a2ea78a5d53cfc5a6559"  # Your Shortlink API key

CHANNELS = [
    ("NeroxaUpdate", "https://t.me/NeroxaUpdate"),
    ("NeroxaOfficial", "https://t.me/NeroxaOfficial")
]

# ==================== DATABASE ====================
DB_PATH = "bot_database.db"

def init_database():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    # Users table
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        last_name TEXT,
        balance INTEGER DEFAULT 0,
        total_earned INTEGER DEFAULT 0,
        total_withdrawn INTEGER DEFAULT 0,
        is_banned BOOLEAN DEFAULT 0,
        is_vip BOOLEAN DEFAULT 0,
        vip_expiry TEXT,
        referral_code TEXT UNIQUE,
        referred_by INTEGER,
        daily_bonus_date TEXT,
        join_date TEXT,
        last_shortlink_time TEXT,
        shortlink_count INTEGER DEFAULT 0
    )''')
    
    # Referrals table
    c.execute('''CREATE TABLE IF NOT EXISTS referrals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        referrer_id INTEGER,
        referred_id INTEGER,
        reward_given BOOLEAN DEFAULT 0,
        date TEXT
    )''')
    
    # Redeem codes table
    c.execute('''CREATE TABLE IF NOT EXISTS redeem_codes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE,
        reward_coin INTEGER DEFAULT 0,
        reward_vip_days INTEGER DEFAULT 0,
        max_uses INTEGER DEFAULT 1,
        uses INTEGER DEFAULT 0,
        expiry_date TEXT,
        created_by INTEGER
    )''')
    
    # Withdrawals table
    c.execute('''CREATE TABLE IF NOT EXISTS withdrawals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        amount INTEGER,
        status TEXT DEFAULT 'pending',
        payment_method TEXT,
        payment_info TEXT,
        request_date TEXT,
        processed_date TEXT
    )''')
    
    # Tasks table
    c.execute('''CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT,
        description TEXT,
        reward INTEGER,
        url TEXT,
        is_active BOOLEAN DEFAULT 1,
        completed_count INTEGER DEFAULT 0
    )''')
    
    # Completed tasks table
    c.execute('''CREATE TABLE IF NOT EXISTS completed_tasks (
        user_id INTEGER,
        task_id INTEGER,
        completed_date TEXT,
        PRIMARY KEY (user_id, task_id)
    )''')
    
    # News table
    c.execute('''CREATE TABLE IF NOT EXISTS news (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT,
        content TEXT,
        date TEXT
    )''')
    
    # Settings table
    c.execute('''CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )''')
    
    # Insert default settings
    default_settings = [
        ('daily_bonus_min', '50'),
        ('daily_bonus_max', '200'),
        ('shortlink_cooldown', '300'),  # seconds
        ('shortlink_reward_min', '5'),
        ('shortlink_reward_max', '15'),
        ('withdraw_min', '500'),
        ('referral_bonus', '50'),
        ('vip_shortlink_multiplier', '2'),
        ('vip_referral_bonus', '100'),
        ('vip_shortlink_cooldown', '120')
    ]
    
    for key, value in default_settings:
        c.execute('INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)', (key, value))
    
    conn.commit()
    conn.close()

init_database()

# ==================== HELPER FUNCTIONS ====================
def get_setting(key: str) -> str:
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT value FROM settings WHERE key = ?', (key,))
    result = c.fetchone()
    conn.close()
    return result[0] if result else None

def update_setting(key: str, value: str):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', (key, value))
    conn.commit()
    conn.close()

def get_user(user_id: int) -> Dict:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute('SELECT * FROM users WHERE user_id = ?', (user_id,))
    user = c.fetchone()
    conn.close()
    return dict(user) if user else None

def create_user(user_id: int, username: str = None, first_name: str = None, last_name: str = None, referred_by: int = None):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    # Generate unique referral code
    referral_code = hashlib.md5(f"{user_id}_{datetime.now()}".encode()).hexdigest()[:8]
    
    c.execute('''INSERT OR IGNORE INTO users 
        (user_id, username, first_name, last_name, referral_code, referred_by, join_date)
        VALUES (?, ?, ?, ?, ?, ?, ?)''',
        (user_id, username, first_name, last_name, referral_code, referred_by, datetime.now().isoformat()))
    
    conn.commit()
    conn.close()
    
    # Handle referral bonus
    if referred_by:
        give_referral_bonus(referred_by, user_id)

def give_referral_bonus(referrer_id: int, referred_id: int):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    # Check if already rewarded
    c.execute('SELECT * FROM referrals WHERE referrer_id = ? AND referred_id = ?', (referrer_id, referred_id))
    if not c.fetchone():
        bonus = int(get_setting('referral_bonus'))
        
        # Check if referrer is VIP
        user = get_user(referrer_id)
        if user and user.get('is_vip'):
            bonus = int(get_setting('vip_referral_bonus'))
        
        c.execute('UPDATE users SET balance = balance + ?, total_earned = total_earned + ? WHERE user_id = ?', 
                 (bonus, bonus, referrer_id))
        c.execute('INSERT INTO referrals (referrer_id, referred_id, date) VALUES (?, ?, ?)',
                 (referrer_id, referred_id, datetime.now().isoformat()))
        conn.commit()
    
    conn.close()

def update_balance(user_id: int, amount: int, add: bool = True):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    if add:
        c.execute('UPDATE users SET balance = balance + ?, total_earned = total_earned + ? WHERE user_id = ?', 
                 (amount, amount, user_id))
    else:
        c.execute('UPDATE users SET balance = balance - ? WHERE user_id = ?', (amount, user_id))
        c.execute('UPDATE users SET total_withdrawn = total_withdrawn + ? WHERE user_id = ?', (amount, user_id))
    conn.commit()
    conn.close()

def is_vip_active(user_id: int) -> bool:
    user = get_user(user_id)
    if not user or not user.get('is_vip'):
        return False
    
    vip_expiry = user.get('vip_expiry')
    if vip_expiry:
        expiry_date = datetime.fromisoformat(vip_expiry)
        if expiry_date > datetime.now():
            return True
        else:
            # Expire VIP
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            c.execute('UPDATE users SET is_vip = 0, vip_expiry = NULL WHERE user_id = ?', (user_id,))
            conn.commit()
            conn.close()
            return False
    return False

def check_channel_membership(user_id: int, bot: Bot) -> bool:
    for channel_name, channel_url in CHANNELS:
        try:
            chat = bot.get_chat_member(chat_id=f"@{channel_name}", user_id=user_id)
            if chat.status in ['left', 'kicked']:
                return False
        except:
            return False
    return True

def get_channels_keyboard():
    builder = InlineKeyboardBuilder()
    for channel_name, channel_url in CHANNELS:
        builder.button(text=f"📢 Join {channel_name}", url=channel_url)
    builder.button(text="✅ Check Membership", callback_data="check_membership")
    builder.adjust(1)
    return builder.as_markup()

def get_main_keyboard(user_id: int):
    builder = InlineKeyboardBuilder()
    builder.button(text="🏠 Dashboard", web_app=WebAppInfo(url=f"https://your-webapp-url.com/dashboard/{user_id}"))
    builder.button(text="💰 Earn Money", callback_data="earn_menu")
    builder.button(text="📋 Tasks", callback_data="tasks_menu")
    builder.button(text="💳 Wallet", callback_data="wallet_menu")
    builder.button(text="⭐ VIP", callback_data="vip_menu")
    builder.button(text="📰 News", callback_data="news_menu")
    builder.button(text="👥 Referrals", callback_data="referrals_menu")
    builder.button(text="🎟️ Redeem Code", callback_data="redeem_menu")
    builder.adjust(2)
    return builder.as_markup()

# ==================== BOT INITIALIZATION ====================
bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

# ==================== STATES ====================
class RedeemState(StatesGroup):
    waiting_for_code = State()

class WithdrawState(StatesGroup):
    waiting_amount = State()
    waiting_method = State()
    waiting_info = State()

class AdminState(StatesGroup):
    waiting_broadcast = State()
    waiting_user_id = State()
    waiting_balance_amount = State()
    waiting_vip_days = State()
    waiting_setting_key = State()
    waiting_setting_value = State()
    waiting_redeem_code = State()
    waiting_redeem_coin = State()
    waiting_redeem_vip_days = State()
    waiting_redeem_max_uses = State()
    waiting_redeem_expiry = State()
    waiting_task_title = State()
    waiting_task_desc = State()
    waiting_task_reward = State()
    waiting_task_url = State()
    waiting_task_id = State()

# ==================== COMMANDS ====================
@dp.message(Command("start"))
async def start_command(message: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    
    # Check force join
    if not check_channel_membership(user_id, bot):
        welcome_text = "🚀 <b>Welcome to EarnBot!</b>\n\n"
        welcome_text += "Please join our channels first to continue:\n\n"
        await message.answer(welcome_text, reply_markup=get_channels_keyboard())
        return
    
    # Handle referral
    args = command.args
    referred_by = None
    if args and args.isdigit():
        referred_by = int(args)
        if referred_by == user_id:
            referred_by = None
    
    # Create or update user
    create_user(
        user_id=user_id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
        last_name=message.from_user.last_name,
        referred_by=referred_by
    )
    
    # Check daily bonus
    user = get_user(user_id)
    today = datetime.now().date().isoformat()
    if user.get('daily_bonus_date') != today:
        min_bonus = int(get_setting('daily_bonus_min'))
        max_bonus = int(get_setting('daily_bonus_max'))
        bonus = random.randint(min_bonus, max_bonus)
        
        if is_vip_active(user_id):
            bonus = int(bonus * 1.5)
        
        update_balance(user_id, bonus, True)
        
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute('UPDATE users SET daily_bonus_date = ? WHERE user_id = ?', (today, user_id))
        conn.commit()
        conn.close()
        
        await message.answer(f"🎉 <b>Daily Bonus!</b>\n\nYou received {bonus} coins!\nKeep earning every day! 💪")
    
    # Welcome message
    welcome = f"👋 <b>Welcome to EarnBot, {message.from_user.first_name}!</b>\n\n"
    welcome += f"💰 Balance: {user.get('balance', 0)} coins\n"
    welcome += f"⭐ VIP: {'✅ Active' if is_vip_active(user_id) else '❌ Inactive'}\n\n"
    welcome += "Use the buttons below to start earning! 🚀"
    
    await message.answer(welcome, reply_markup=get_main_keyboard(user_id))

@dp.callback_query(F.data == "check_membership")
async def check_membership_callback(callback: CallbackQuery):
    if check_channel_membership(callback.from_user.id, bot):
        await callback.message.edit_text("✅ <b>Success!</b>\n\nYou are now a member. Use /start to continue.")
    else:
        await callback.answer("❌ Please join all channels first!", show_alert=True)

# ==================== EARN MENU ====================
@dp.callback_query(F.data == "earn_menu")
async def earn_menu_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    user = get_user(user_id)
    
    text = "💰 <b>Earn Money</b>\n\n"
    text += f"Your Balance: <b>{user['balance']} coins</b>\n"
    text += f"VIP Active: {'✅' if is_vip_active(user_id) else '❌'}\n\n"
    text += "Choose earning method:"
    
    builder = InlineKeyboardBuilder()
    builder.button(text="🔗 Shortlink Tasks", callback_data="shortlink_earn")
    builder.button(text="📱 Sponsored Tasks", callback_data="sponsored_tasks")
    builder.button(text="👥 Refer & Earn", callback_data="referrals_menu")
    builder.button(text="🎁 Daily Bonus", callback_data="daily_bonus")
    builder.button(text="🔙 Back", callback_data="back_to_main")
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markdown())

@dp.callback_query(F.data == "shortlink_earn")
async def shortlink_earn_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    
    if not check_channel_membership(user_id, bot):
        await callback.answer("❌ Please join all channels first!", show_alert=True)
        return
    
    user = get_user(user_id)
    cooldown_seconds = int(get_setting('shortlink_cooldown'))
    if is_vip_active(user_id):
        cooldown_seconds = int(get_setting('vip_shortlink_cooldown'))
    
    last_time = user.get('last_shortlink_time')
    if last_time:
        last_time_dt = datetime.fromisoformat(last_time)
        time_diff = (datetime.now() - last_time_dt).total_seconds()
        if time_diff < cooldown_seconds:
            remaining = int(cooldown_seconds - time_diff)
            await callback.answer(f"⏰ Cooldown! Wait {remaining} seconds", show_alert=True)
            return
    
    # Generate unique link with user ID
    min_reward = int(get_setting('shortlink_reward_min'))
    max_reward = int(get_setting('shortlink_reward_max'))
    reward = random.randint(min_reward, max_reward)
    
    if is_vip_active(user_id):
        multiplier = int(get_setting('vip_shortlink_multiplier'))
        reward *= multiplier
    
    # Demo shortlink (replace with actual API)
    shortlink_url = f"https://shrinkme.io/api?api={SHORTLINK_API}&url=https://t.me/{bot.username}?start={user_id}"
    
    text = f"🔗 <b>Shortlink Task</b>\n\n"
    text += f"💰 Reward: <b>{reward} coins</b>\n"
    text += f"⏰ Cooldown: {cooldown_seconds} seconds\n\n"
    text += "Click the link below, wait 5 seconds, then click 'Verify':"
    
    builder = InlineKeyboardBuilder()
    builder.button(text="🔗 Open Shortlink", url=shortlink_url)
    builder.button(text="✅ Verify Completion", callback_data=f"verify_shortlink_{reward}")
    builder.button(text="🔙 Back", callback_data="earn_menu")
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())

@dp.callback_query(F.data.startswith("verify_shortlink_"))
async def verify_shortlink_callback(callback: CallbackQuery):
    reward = int(callback.data.split("_")[2])
    user_id = callback.from_user.id
    
    # Update last time
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('UPDATE users SET last_shortlink_time = ?, shortlink_count = shortlink_count + 1 WHERE user_id = ?',
             (datetime.now().isoformat(), user_id))
    conn.commit()
    conn.close()
    
    # Add reward
    update_balance(user_id, reward, True)
    
    await callback.answer(f"✅ +{reward} coins earned!", show_alert=True)
    await callback.message.edit_text(f"✅ <b>Success!</b>\n\nYou earned {reward} coins!\n\nUse /start to continue.", 
                                     reply_markup=get_main_keyboard(user_id))

@dp.callback_query(F.data == "daily_bonus")
async def daily_bonus_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    user = get_user(user_id)
    
    today = datetime.now().date().isoformat()
    if user.get('daily_bonus_date') == today:
        await callback.answer("❌ You already claimed today's bonus!", show_alert=True)
        return
    
    min_bonus = int(get_setting('daily_bonus_min'))
    max_bonus = int(get_setting('daily_bonus_max'))
    bonus = random.randint(min_bonus, max_bonus)
    
    if is_vip_active(user_id):
        bonus = int(bonus * 1.5)
    
    update_balance(user_id, bonus, True)
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('UPDATE users SET daily_bonus_date = ? WHERE user_id = ?', (today, user_id))
    conn.commit()
    conn.close()
    
    await callback.answer(f"🎉 +{bonus} coins from daily bonus!", show_alert=True)
    await callback.message.edit_text(f"🎉 <b>Daily Bonus Claimed!</b>\n\nYou received {bonus} coins!\nCome back tomorrow for more! 💪",
                                     reply_markup=get_main_keyboard(user_id))

# ==================== TASKS MENU ====================
@dp.callback_query(F.data == "tasks_menu")
async def tasks_menu_callback(callback: CallbackQuery):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute('SELECT * FROM tasks WHERE is_active = 1')
    tasks = c.fetchall()
    conn.close()
    
    if not tasks:
        await callback.answer("📭 No tasks available now!", show_alert=True)
        return
    
    text = "📋 <b>Available Tasks</b>\n\n"
    
    builder = InlineKeyboardBuilder()
    for task in tasks:
        text += f"📌 <b>{task['title']}</b>\n"
        text += f"   Reward: {task['reward']} coins\n"
        text += f"   {task['description'][:50]}...\n\n"
        builder.button(text=f"✨ {task['title']} - {task['reward']}💰", callback_data=f"start_task_{task['id']}")
    
    builder.button(text="🔙 Back", callback_data="back_to_main")
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())

@dp.callback_query(F.data.startswith("start_task_"))
async def start_task_callback(callback: CallbackQuery):
    task_id = int(callback.data.split("_")[2])
    user_id = callback.from_user.id
    
    # Check if already completed
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT * FROM completed_tasks WHERE user_id = ? AND task_id = ?', (user_id, task_id))
    if c.fetchone():
        await callback.answer("❌ You already completed this task!", show_alert=True)
        conn.close()
        return
    
    c.execute('SELECT * FROM tasks WHERE id = ?', (task_id,))
    task = c.fetchone()
    conn.close()
    
    if not task:
        await callback.answer("❌ Task not found!", show_alert=True)
        return
    
    text = f"📌 <b>{task[1]}</b>\n\n"
    text += f"Description: {task[2]}\n"
    text += f"Reward: <b>{task[3]} coins</b>\n\n"
    text += "Complete the task by visiting the link, then click verify:"
    
    builder = InlineKeyboardBuilder()
    builder.button(text="🔗 Open Link", url=task[4])
    builder.button(text="✅ Verify Completion", callback_data=f"verify_task_{task_id}")
    builder.button(text="🔙 Back", callback_data="tasks_menu")
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())

@dp.callback_query(F.data.startswith("verify_task_"))
async def verify_task_callback(callback: CallbackQuery):
    task_id = int(callback.data.split("_")[2])
    user_id = callback.from_user.id
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    # Check if already completed
    c.execute('SELECT * FROM completed_tasks WHERE user_id = ? AND task_id = ?', (user_id, task_id))
    if c.fetchone():
        await callback.answer("❌ Task already completed!", show_alert=True)
        conn.close()
        return
    
    c.execute('SELECT reward FROM tasks WHERE id = ?', (task_id,))
    task = c.fetchone()
    
    if task:
        reward = task[0]
        
        # Mark as completed
        c.execute('INSERT INTO completed_tasks (user_id, task_id, completed_date) VALUES (?, ?, ?)',
                 (user_id, task_id, datetime.now().isoformat()))
        c.execute('UPDATE tasks SET completed_count = completed_count + 1 WHERE id = ?', (task_id,))
        conn.commit()
        
        # Add reward
        update_balance(user_id, reward, True)
        
        await callback.answer(f"✅ +{reward} coins earned!", show_alert=True)
        await callback.message.edit_text(f"✅ <b>Task Completed!</b>\n\nYou earned {reward} coins!\n\nUse /start to continue.",
                                         reply_markup=get_main_keyboard(user_id))
    else:
        await callback.answer("❌ Task not found!", show_alert=True)
    
    conn.close()

# ==================== WALLET MENU ====================
@dp.callback_query(F.data == "wallet_menu")
async def wallet_menu_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    user = get_user(user_id)
    
    text = "💳 <b>Your Wallet</b>\n\n"
    text += f"💰 Balance: <b>{user['balance']} coins</b>\n"
    text += f"📈 Total Earned: <b>{user['total_earned']} coins</b>\n"
    text += f"📉 Total Withdrawn: <b>{user['total_withdrawn']} coins</b>\n\n"
    text += f"🔹 Minimum Withdrawal: {get_setting('withdraw_min')} coins"
    
    builder = InlineKeyboardBuilder()
    builder.button(text="💸 Withdraw", callback_data="withdraw_start")
    builder.button(text="📊 Transaction History", callback_data="transaction_history")
    builder.button(text="🔙 Back", callback_data="back_to_main")
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())

@dp.callback_query(F.data == "withdraw_start")
async def withdraw_start_callback(callback: CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    user = get_user(user_id)
    min_withdraw = int(get_setting('withdraw_min'))
    
    if user['balance'] < min_withdraw:
        await callback.answer(f"❌ Minimum withdrawal is {min_withdraw} coins!", show_alert=True)
        return
    
    await state.set_state(WithdrawState.waiting_amount)
    await callback.message.edit_text(
        f"💰 <b>Withdrawal Request</b>\n\n"
        f"Your Balance: {user['balance']} coins\n"
        f"Minimum: {min_withdraw} coins\n\n"
        f"Enter amount to withdraw (max {user['balance']}):",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Cancel", callback_data="wallet_menu")]])
    )

@dp.message(WithdrawState.waiting_amount)
async def withdraw_amount_handler(message: Message, state: FSMContext):
    try:
        amount = int(message.text)
        user_id = message.from_user.id
        user = get_user(user_id)
        min_withdraw = int(get_setting('withdraw_min'))
        
        if amount < min_withdraw:
            await message.answer(f"❌ Amount must be at least {min_withdraw} coins!")
            return
        
        if amount > user['balance']:
            await message.answer(f"❌ Insufficient balance! You have {user['balance']} coins")
            return
        
        await state.update_data(amount=amount)
        await state.set_state(WithdrawState.waiting_method)
        
        builder = InlineKeyboardBuilder()
        builder.button(text="💳 Bkash", callback_data="withdraw_method_bkash")
        builder.button(text="💳 Nagad", callback_data="withdraw_method_nagad")
        builder.button(text="💳 Rocket", callback_data="withdraw_method_rocket")
        builder.button(text="🔙 Cancel", callback_data="wallet_menu")
        builder.adjust(1)
        
        await message.answer("💰 <b>Select Payment Method:</b>", reply_markup=builder.as_markup())
        
    except ValueError:
        await message.answer("❌ Please enter a valid number!")

@dp.callback_query(F.data.startswith("withdraw_method_"))
async def withdraw_method_callback(callback: CallbackQuery, state: FSMContext):
    method = callback.data.split("_")[2]
    await state.update_data(method=method)
    await state.set_state(WithdrawState.waiting_info)
    
    await callback.message.edit_text(
        f"📱 <b>Payment Information</b>\n\n"
        f"Selected: {method.upper()}\n\n"
        f"Please send your {method.upper()} account number/ID:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Cancel", callback_data="wallet_menu")]])
    )

@dp.message(WithdrawState.waiting_info)
async def withdraw_info_handler(message: Message, state: FSMContext):
    info = message.text
    data = await state.get_data()
    amount = data['amount']
    method = data['method']
    user_id = message.from_user.id
    
    # Create withdrawal request
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''INSERT INTO withdrawals (user_id, amount, payment_method, payment_info, request_date, status)
                 VALUES (?, ?, ?, ?, ?, ?)''',
              (user_id, amount, method, info, datetime.now().isoformat(), 'pending'))
    conn.commit()
    conn.close()
    
    # Deduct balance
    update_balance(user_id, amount, False)
    
    await state.clear()
    await message.answer(
        f"✅ <b>Withdrawal Request Sent!</b>\n\n"
        f"Amount: {amount} coins\n"
        f"Method: {method.upper()}\n"
        f"Info: {info}\n\n"
        f"Your request will be processed soon.",
        reply_markup=get_main_keyboard(user_id)
    )
    
    # Notify admin
    await bot.send_message(
        ADMIN_ID,
        f"💰 <b>New Withdrawal Request!</b>\n\n"
        f"User: <a href='tg://user?id={user_id}'>{message.from_user.first_name}</a>\n"
        f"Amount: {amount} coins\n"
        f"Method: {method.upper()}\n"
        f"Info: {info}"
    )

@dp.callback_query(F.data == "back_to_main")
async def back_to_main_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    user = get_user(user_id)
    
    welcome = f"👋 <b>Welcome Back, {callback.from_user.first_name}!</b>\n\n"
    welcome += f"💰 Balance: {user.get('balance', 0)} coins\n"
    welcome += f"⭐ VIP: {'✅ Active' if is_vip_active(user_id) else '❌ Inactive'}\n\n"
    welcome += "Choose an option:"
    
    await callback.message.edit_text(welcome, reply_markup=get_main_keyboard(user_id))

# ==================== VIP MENU ====================
@dp.callback_query(F.data == "vip_menu")
async def vip_menu_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    is_vip = is_vip_active(user_id)
    
    text = "⭐ <b>VIP Membership</b>\n\n"
    
    if is_vip:
        user = get_user(user_id)
        expiry = datetime.fromisoformat(user['vip_expiry'])
        text += f"✅ <b>VIP Active!</b>\n"
        text += f"Expires: {expiry.strftime('%Y-%m-%d %H:%M')}\n\n"
    else:
        text += "❌ <b>VIP Inactive</b>\n\n"
    
    text += "<b>VIP Benefits:</b>\n"
    text += f"💰 2x Shortlink Rewards\n"
    text += f"⏰ Reduced Cooldown ({int(get_setting('vip_shortlink_cooldown'))}s instead of {get_setting('shortlink_cooldown')}s)\n"
    text += f"👥 {get_setting('vip_referral_bonus')} coins per referral (instead of {get_setting('referral_bonus')})\n"
    text += f"🎁 1.5x Daily Bonus\n\n"
    text += "<b>Purchase VIP (Telegram Stars):</b>\n"
    text += "⭐ 7 days - 100 Stars\n"
    text += "⭐ 30 days - 300 Stars\n"
    text += "⭐ 90 days - 750 Stars"
    
    builder = InlineKeyboardBuilder()
    if not is_vip:
        builder.button(text="⭐ Buy 7 Days (100⭐)", callback_data="buy_vip_7")
        builder.button(text="⭐ Buy 30 Days (300⭐)", callback_data="buy_vip_30")
        builder.button(text="⭐ Buy 90 Days (750⭐)", callback_data="buy_vip_90")
    builder.button(text="🔙 Back", callback_data="back_to_main")
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())

@dp.callback_query(F.data.startswith("buy_vip_"))
async def buy_vip_callback(callback: CallbackQuery):
    days = int(callback.data.split("_")[2])
    stars_cost = {7: 100, 30: 300, 90: 750}[days]
    
    # Create invoice (requires Telegram Stars support)
    await bot.send_message(
        callback.from_user.id,
        f"⭐ <b>VIP Purchase</b>\n\n"
        f"Duration: {days} days\n"
        f"Cost: {stars_cost} Telegram Stars\n\n"
        f"Click below to purchase:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[
                InlineKeyboardButton(text=f"⭐ Buy for {stars_cost} Stars", 
                                   callback_data=f"confirm_vip_{days}_{stars_cost}")
            ]]
        )
    )

@dp.callback_query(F.data.startswith("confirm_vip_"))
async def confirm_vip_callback(callback: CallbackQuery):
    parts = callback.data.split("_")
    days = int(parts[2])
    stars_cost = int(parts[3])
    
    user_id = callback.from_user.id
    
    # Update VIP status
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    user = get_user(user_id)
    current_expiry = user.get('vip_expiry')
    
    if current_expiry and datetime.fromisoformat(current_expiry) > datetime.now():
        new_expiry = datetime.fromisoformat(current_expiry) + timedelta(days=days)
    else:
        new_expiry = datetime.now() + timedelta(days=days)
    
    c.execute('UPDATE users SET is_vip = 1, vip_expiry = ? WHERE user_id = ?', 
             (new_expiry.isoformat(), user_id))
    conn.commit()
    conn.close()
    
    await callback.answer(f"✅ VIP activated for {days} days!", show_alert=True)
    await callback.message.edit_text(f"⭐ <b>VIP Activated!</b>\n\nYour VIP membership is active until {new_expiry.strftime('%Y-%m-%d %H:%M')}",
                                    reply_markup=get_main_keyboard(user_id))

# ==================== REFERRALS MENU ====================
@dp.callback_query(F.data == "referrals_menu")
async def referrals_menu_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    user = get_user(user_id)
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT COUNT(*) FROM users WHERE referred_by = ?', (user_id,))
    referral_count = c.fetchone()[0]
    c.execute('SELECT SUM(reward_given) FROM referrals WHERE referrer_id = ?', (user_id,))
    total_bonus = c.fetchone()[0] or 0
    conn.close()
    
    bot_username = (await bot.get_me()).username
    referral_link = f"https://t.me/{bot_username}?start={user_id}"
    
    text = "👥 <b>Referral Program</b>\n\n"
    text += f"Your Referral Code: <code>{user['referral_code']}</code>\n"
    text += f"Referral Link: <code>{referral_link}</code>\n\n"
    text += f"👥 Referrals: {referral_count}\n"
    text += f"💰 Total Bonus Earned: {total_bonus} coins\n\n"
    text += f"<b>Referral Rewards:</b>\n"
    text += f"🎁 {get_setting('referral_bonus')} coins per referral\n"
    text += f"⭐ VIP: {get_setting('vip_referral_bonus')} coins per referral\n\n"
    text += "Share your link and earn!"
    
    builder = InlineKeyboardBuilder()
    builder.button(text="📤 Share Link", switch_inline_query=f"Join EarnBot and earn coins! {referral_link}")
    builder.button(text="🔙 Back", callback_data="back_to_main")
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())

# ==================== REDEEM MENU ====================
@dp.callback_query(F.data == "redeem_menu")
async def redeem_menu_callback(callback: CallbackQuery, state: FSMContext):
    await state.set_state(RedeemState.waiting_for_code)
    await callback.message.edit_text(
        "🎟️ <b>Redeem Code</b>\n\n"
        "Enter your redeem code:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Back", callback_data="back_to_main")]])
    )

@dp.message(RedeemState.waiting_for_code)
async def redeem_code_handler(message: Message, state: FSMContext):
    code = message.text.strip().upper()
    user_id = message.from_user.id
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT * FROM redeem_codes WHERE code = ?', (code,))
    redeem = c.fetchone()
    
    if not redeem:
        await message.answer("❌ Invalid redeem code!")
        await state.clear()
        return
    
    redeem_id, code, reward_coin, reward_vip_days, max_uses, uses, expiry_date, created_by = redeem
    
    # Check expiry
    if expiry_date:
        expiry = datetime.fromisoformat(expiry_date)
        if expiry < datetime.now():
            await message.answer("❌ This code has expired!")
            await state.clear()
            return
    
    # Check usage limit
    if uses >= max_uses:
        await message.answer("❌ This code has reached its usage limit!")
        await state.clear()
        return
    
    # Apply rewards
    if reward_coin > 0:
        update_balance(user_id, reward_coin, True)
        await message.answer(f"✅ +{reward_coin} coins added to your balance!")
    
    if reward_vip_days > 0:
        conn2 = sqlite3.connect(DB_PATH)
        c2 = conn2.cursor()
        user = get_user(user_id)
        current_expiry = user.get('vip_expiry')
        
        if current_expiry and datetime.fromisoformat(current_expiry) > datetime.now():
            new_expiry = datetime.fromisoformat(current_expiry) + timedelta(days=reward_vip_days)
        else:
            new_expiry = datetime.now() + timedelta(days=reward_vip_days)
        
        c2.execute('UPDATE users SET is_vip = 1, vip_expiry = ? WHERE user_id = ?', 
                  (new_expiry.isoformat(), user_id))
        conn2.commit()
        conn2.close()
        
        await message.answer(f"⭐ +{reward_vip_days} days of VIP added!")
    
    # Update usage
    c.execute('UPDATE redeem_codes SET uses = uses + 1 WHERE id = ?', (redeem_id,))
    conn.commit()
    conn.close()
    
    await state.clear()
    await message.answer("🎟️ <b>Code Redeemed Successfully!</b>\n\nUse /start to check your rewards.",
                        reply_markup=get_main_keyboard(user_id))

# ==================== NEWS MENU ====================
@dp.callback_query(F.data == "news_menu")
async def news_menu_callback(callback: CallbackQuery):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute('SELECT * FROM news ORDER BY date DESC LIMIT 10')
    news_items = c.fetchall()
    conn.close()
    
    if not news_items:
        text = "📰 <b>Latest News</b>\n\nNo news available."
    else:
        text = "📰 <b>Latest News</b>\n\n"
        for news in news_items:
            text += f"📌 <b>{news['title']}</b>\n"
            text += f"{news['content']}\n"
            text += f"<i>{datetime.fromisoformat(news['date']).strftime('%Y-%m-%d')}</i>\n\n"
    
    builder = InlineKeyboardBuilder()
    builder.button(text="🔄 Refresh", callback_data="news_menu")
    builder.button(text="🔙 Back", callback_data="back_to_main")
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())

# ==================== ADMIN PANEL ====================
def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID

@dp.message(Command("admin"))
async def admin_command(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("❌ You are not authorized to access admin panel!")
        return
    
    text = "👑 <b>Admin Panel</b>\n\nChoose an option:"
    
    builder = InlineKeyboardBuilder()
    builder.button(text="👥 Manage Users", callback_data="admin_users")
    builder.button(text="💰 Balance Control", callback_data="admin_balance")
    builder.button(text="⭐ VIP Control", callback_data="admin_vip")
    builder.button(text="🚫 Ban/Unban User", callback_data="admin_ban")
    builder.button(text="⚙️ Settings", callback_data="admin_settings")
    builder.button(text="💰 Withdrawals", callback_data="admin_withdrawals")
    builder.button(text="📢 Broadcast", callback_data="admin_broadcast")
    builder.button(text="🎟️ Create Redeem Code", callback_data="admin_redeem_create")
    builder.button(text="📋 Manage Tasks", callback_data="admin_tasks")
    builder.button(text="📰 Post News", callback_data="admin_news")
    builder.button(text="📊 Statistics", callback_data="admin_stats")
    builder.adjust(2)
    
    await message.answer(text, reply_markup=builder.as_markup())

@dp.callback_query(F.data.startswith("admin_"))
async def admin_callbacks(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("❌ Unauthorized!", show_alert=True)
        return
    
    action = callback.data.split("_")[1]
    
    if action == "users":
        await admin_users_menu(callback)
    elif action == "balance":
        await admin_balance_menu(callback, state)
    elif action == "vip":
        await admin_vip_menu(callback, state)
    elif action == "ban":
        await admin_ban_menu(callback, state)
    elif action == "settings":
        await admin_settings_menu(callback)
    elif action == "withdrawals":
        await admin_withdrawals_menu(callback)
    elif action == "broadcast":
        await admin_broadcast_menu(callback, state)
    elif action == "redeem":
        await admin_redeem_menu(callback, state)
    elif action == "tasks":
        await admin_tasks_menu(callback)
    elif action == "news":
        await admin_news_menu(callback, state)
    elif action == "stats":
        await admin_stats_menu(callback)

async def admin_users_menu(callback: CallbackQuery):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT COUNT(*) FROM users')
    total_users = c.fetchone()[0]
    c.execute('SELECT COUNT(*) FROM users WHERE is_banned = 1')
    banned_users = c.fetchone()[0]
    c.execute('SELECT COUNT(*) FROM users WHERE is_vip = 1')
    vip_users = c.fetchone()[0]
    conn.close()
    
    text = f"👥 <b>User Statistics</b>\n\n"
    text += f"Total Users: {total_users}\n"
    text += f"Active Users: {total_users - banned_users}\n"
    text += f"Banned Users: {banned_users}\n"
    text += f"VIP Users: {vip_users}"
    
    builder = InlineKeyboardBuilder()
    builder.button(text="🔍 Search User", callback_data="admin_search_user")
    builder.button(text="📜 List Users", callback_data="admin_list_users")
    builder.button(text="🔙 Back", callback_data="admin_back")
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())

async def admin_balance_menu(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminState.waiting_user_id)
    await state.update_data(action="balance")
    await callback.message.edit_text(
        "💰 <b>Balance Control</b>\n\n"
        "Send the user ID to modify balance:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Cancel", callback_data="admin_back")]])
    )

async def admin_vip_menu(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminState.waiting_user_id)
    await state.update_data(action="vip")
    await callback.message.edit_text(
        "⭐ <b>VIP Control</b>\n\n"
        "Send the user ID:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Cancel", callback_data="admin_back")]])
    )

async def admin_ban_menu(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminState.waiting_user_id)
    await state.update_data(action="ban")
    await callback.message.edit_text(
        "🚫 <b>Ban/Unban User</b>\n\n"
        "Send the user ID:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Cancel", callback_data="admin_back")]])
    )

async def admin_settings_menu(callback: CallbackQuery):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT key, value FROM settings ORDER BY key')
    settings = c.fetchall()
    conn.close()
    
    text = "⚙️ <b>Settings</b>\n\n"
    for key, value in settings:
        text += f"• {key}: <code>{value}</code>\n"
    
    builder = InlineKeyboardBuilder()
    builder.button(text="✏️ Edit Setting", callback_data="admin_edit_setting")
    builder.button(text="🔙 Back", callback_data="admin_back")
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())

async def admin_withdrawals_menu(callback: CallbackQuery):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute('SELECT * FROM withdrawals WHERE status = "pending" ORDER BY request_date ASC')
    withdrawals = c.fetchall()
    conn.close()
    
    if not withdrawals:
        await callback.answer("No pending withdrawals!", show_alert=True)
        return
    
    for w in withdrawals:
        text = f"💰 <b>Withdrawal Request #{w['id']}</b>\n\n"
        text += f"User ID: {w['user_id']}\n"
        text += f"Amount: {w['amount']} coins\n"
        text += f"Method: {w['payment_method'].upper()}\n"
        text += f"Info: {w['payment_info']}\n"
        text += f"Date: {datetime.fromisoformat(w['request_date']).strftime('%Y-%m-%d %H:%M')}"
        
        builder = InlineKeyboardBuilder()
        builder.button(text="✅ Approve", callback_data=f"approve_withdraw_{w['id']}")
        builder.button(text="❌ Reject", callback_data=f"reject_withdraw_{w['id']}")
        builder.button(text="🔙 Back", callback_data="admin_back")
        builder.adjust(2)
        
        await callback.message.answer(text, reply_markup=builder.as_markup())

@dp.callback_query(F.data.startswith("approve_withdraw_"))
async def approve_withdraw_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("❌ Unauthorized!", show_alert=True)
        return
    
    withdraw_id = int(callback.data.split("_")[2])
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('UPDATE withdrawals SET status = "approved", processed_date = ? WHERE id = ?',
             (datetime.now().isoformat(), withdraw_id))
    c.execute('SELECT user_id, amount FROM withdrawals WHERE id = ?', (withdraw_id,))
    withdraw = c.fetchone()
    conn.commit()
    conn.close()
    
    if withdraw:
        user_id, amount = withdraw
        await bot.send_message(user_id, f"✅ <b>Withdrawal Approved!</b>\n\nAmount: {amount} coins\n\nYour payment has been processed.")
        await callback.answer("✅ Withdrawal approved!", show_alert=True)

@dp.callback_query(F.data.startswith("reject_withdraw_"))
async def reject_withdraw_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("❌ Unauthorized!", show_alert=True)
        return
    
    withdraw_id = int(callback.data.split("_")[2])
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT user_id, amount FROM withdrawals WHERE id = ?', (withdraw_id,))
    withdraw = c.fetchone()
    c.execute('UPDATE withdrawals SET status = "rejected", processed_date = ? WHERE id = ?',
             (datetime.now().isoformat(), withdraw_id))
    conn.commit()
    conn.close()
    
    if withdraw:
        user_id, amount = withdraw
        # Refund balance
        update_balance(user_id, amount, True)
        await bot.send_message(user_id, f"❌ <b>Withdrawal Rejected!</b>\n\nAmount: {amount} coins\n\n{amount} coins have been refunded to your balance.")
        await callback.answer("❌ Withdrawal rejected!", show_alert=True)

async def admin_broadcast_menu(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminState.waiting_broadcast)
    await callback.message.edit_text(
        "📢 <b>Broadcast Message</b>\n\n"
        "Send the message to broadcast to all users (can include HTML formatting):",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Cancel", callback_data="admin_back")]])
    )

@dp.message(AdminState.waiting_broadcast)
async def broadcast_handler(message: Message, state: FSMContext):
    broadcast_text = message.text or message.caption
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT user_id FROM users WHERE is_banned = 0')
    users = c.fetchall()
    conn.close()
    
    success = 0
    fail = 0
    
    status_msg = await message.answer("📡 Broadcasting message... Please wait.")
    
    for user in users:
        try:
            await bot.send_message(user[0], broadcast_text)
            success += 1
        except:
            fail += 1
        await asyncio.sleep(0.05)  # Avoid flood limits
    
    await status_msg.edit_text(f"✅ Broadcast completed!\n\nSent: {success}\nFailed: {fail}")
    await state.clear()

async def admin_redeem_menu(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminState.waiting_redeem_code)
    await callback.message.edit_text(
        "🎟️ <b>Create Redeem Code</b>\n\n"
        "Enter the redeem code (e.g., SUMMER2024):\n"
        "Leave empty for auto-generated:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Cancel", callback_data="admin_back")]])
    )

@dp.message(AdminState.waiting_redeem_code)
async def redeem_code_create_step1(message: Message, state: FSMContext):
    code = message.text.strip().upper()
    if not code:
        code = hashlib.md5(f"{datetime.now()}_{random.randint(1000,9999)}".encode()).hexdigest()[:8].upper()
    
    await state.update_data(code=code)
    await state.set_state(AdminState.waiting_redeem_coin)
    await message.answer("💰 Enter coin reward (0 for none):")

@dp.message(AdminState.waiting_redeem_coin)
async def redeem_code_create_step2(message: Message, state: FSMContext):
    try:
        coin = int(message.text)
        await state.update_data(coin=coin)
        await state.set_state(AdminState.waiting_redeem_vip_days)
        await message.answer("⭐ Enter VIP days reward (0 for none):")
    except ValueError:
        await message.answer("❌ Please enter a valid number!")

@dp.message(AdminState.waiting_redeem_vip_days)
async def redeem_code_create_step3(message: Message, state: FSMContext):
    try:
        vip_days = int(message.text)
        await state.update_data(vip_days=vip_days)
        await state.set_state(AdminState.waiting_redeem_max_uses)
        await message.answer("📊 Enter maximum uses (1 for single use):")
    except ValueError:
        await message.answer("❌ Please enter a valid number!")

@dp.message(AdminState.waiting_redeem_max_uses)
async def redeem_code_create_step4(message: Message, state: FSMContext):
    try:
        max_uses = int(message.text)
        await state.update_data(max_uses=max_uses)
        await state.set_state(AdminState.waiting_redeem_expiry)
        await message.answer("📅 Enter expiry (days from now, 0 for no expiry):")
    except ValueError:
        await message.answer("❌ Please enter a valid number!")

@dp.message(AdminState.waiting_redeem_expiry)
async def redeem_code_create_step5(message: Message, state: FSMContext):
    try:
        days = int(message.text)
        data = await state.get_data()
        
        expiry = None
        if days > 0:
            expiry = (datetime.now() + timedelta(days=days)).isoformat()
        
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute('''INSERT INTO redeem_codes (code, reward_coin, reward_vip_days, max_uses, expiry_date, created_by)
                     VALUES (?, ?, ?, ?, ?, ?)''',
                  (data['code'], data['coin'], data['vip_days'], data['max_uses'], expiry, ADMIN_ID))
        conn.commit()
        conn.close()
        
        await state.clear()
        await message.answer(
            f"✅ <b>Redeem Code Created!</b>\n\n"
            f"Code: <code>{data['code']}</code>\n"
            f"Coin Reward: {data['coin']}\n"
            f"VIP Days: {data['vip_days']}\n"
            f"Max Uses: {data['max_uses']}\n"
            f"Expiry: {days} days" + (" (no expiry)" if days == 0 else "")
        )
    except ValueError:
        await message.answer("❌ Please enter a valid number!")

async def admin_tasks_menu(callback: CallbackQuery):
    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Add Task", callback_data="admin_add_task")
    builder.button(text="✏️ Edit Task", callback_data="admin_edit_task")
    builder.button(text="🗑️ Delete Task", callback_data="admin_delete_task")
    builder.button(text="📋 List Tasks", callback_data="admin_list_tasks")
    builder.button(text="🔙 Back", callback_data="admin_back")
    builder.adjust(1)
    
    await callback.message.edit_text("📋 <b>Task Management</b>\n\nChoose an option:", reply_markup=builder.as_markup())

@dp.callback_query(F.data == "admin_add_task")
async def admin_add_task_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminState.waiting_task_title)
    await callback.message.edit_text(
        "➕ <b>Add New Task</b>\n\n"
        "Enter task title:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Cancel", callback_data="admin_back")]])
    )

@dp.message(AdminState.waiting_task_title)
async def add_task_title(message: Message, state: FSMContext):
    await state.update_data(title=message.text)
    await state.set_state(AdminState.waiting_task_desc)
    await message.answer("📝 Enter task description:")

@dp.message(AdminState.waiting_task_desc)
async def add_task_desc(message: Message, state: FSMContext):
    await state.update_data(desc=message.text)
    await state.set_state(AdminState.waiting_task_reward)
    await message.answer("💰 Enter task reward (coins):")

@dp.message(AdminState.waiting_task_reward)
async def add_task_reward(message: Message, state: FSMContext):
    try:
        reward = int(message.text)
        await state.update_data(reward=reward)
        await state.set_state(AdminState.waiting_task_url)
        await message.answer("🔗 Enter task URL:")
    except ValueError:
        await message.answer("❌ Please enter a valid number!")

@dp.message(AdminState.waiting_task_url)
async def add_task_url(message: Message, state: FSMContext):
    data = await state.get_data()
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('INSERT INTO tasks (title, description, reward, url, is_active) VALUES (?, ?, ?, ?, ?)',
             (data['title'], data['desc'], data['reward'], message.text, 1))
    conn.commit()
    task_id = c.lastrowid
    conn.close()
    
    await state.clear()
    await message.answer(f"✅ <b>Task Added Successfully!</b>\n\nID: {task_id}\nTitle: {data['title']}\nReward: {data['reward']} coins")

async def admin_news_menu(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminState.waiting_broadcast)
    await state.update_data(action="news")
    await callback.message.edit_text(
        "📰 <b>Post News</b>\n\n"
        "Send the news content (format: TITLE|CONTENT):\n"
        "Example: New Update|We have added new tasks!",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Cancel", callback_data="admin_back")]])
    )

@dp.message(AdminState.waiting_broadcast)
async def post_news_handler(message: Message, state: FSMContext):
    data = await state.get_data()
    if data.get('action') == "news":
        try:
            title, content = message.text.split('|', 1)
            title = title.strip()
            content = content.strip()
            
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            c.execute('INSERT INTO news (title, content, date) VALUES (?, ?, ?)',
                     (title, content, datetime.now().isoformat()))
            conn.commit()
            conn.close()
            
            await message.answer(f"✅ News posted successfully!\n\nTitle: {title}")
            await state.clear()
        except:
            await message.answer("❌ Invalid format! Use: TITLE|CONTENT")

async def admin_stats_menu(callback: CallbackQuery):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    c.execute('SELECT COUNT(*) FROM users')
    total_users = c.fetchone()[0]
    
    c.execute('SELECT SUM(balance) FROM users')
    total_balance = c.fetchone()[0] or 0
    
    c.execute('SELECT SUM(total_earned) FROM users')
    total_earned = c.fetchone()[0] or 0
    
    c.execute('SELECT SUM(total_withdrawn) FROM users')
    total_withdrawn = c.fetchone()[0] or 0
    
    c.execute('SELECT COUNT(*) FROM withdrawals WHERE status = "pending"')
    pending_withdrawals = c.fetchone()[0]
    
    c.execute('SELECT COUNT(*) FROM users WHERE is_vip = 1')
    vip_users = c.fetchone()[0]
    
    c.execute('SELECT COUNT(*) FROM tasks WHERE is_active = 1')
    active_tasks = c.fetchone()[0]
    
    conn.close()
    
    text = "📊 <b>Bot Statistics</b>\n\n"
    text += f"👥 Total Users: {total_users}\n"
    text += f"⭐ VIP Users: {vip_users}\n"
    text += f"💰 Total Balance: {total_balance} coins\n"
    text += f"📈 Total Earned: {total_earned} coins\n"
    text += f"📉 Total Withdrawn: {total_withdrawn} coins\n"
    text += f"⏳ Pending Withdrawals: {pending_withdrawals}\n"
    text += f"📋 Active Tasks: {active_tasks}"
    
    builder = InlineKeyboardBuilder()
    builder.button(text="🔄 Refresh", callback_data="admin_stats")
    builder.button(text="🔙 Back", callback_data="admin_back")
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())

@dp.callback_query(F.data == "admin_back")
async def admin_back_callback(callback: CallbackQuery):
    await admin_command(callback.message)

@dp.callback_query(F.data == "admin_edit_setting")
async def admin_edit_setting_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AdminState.waiting_setting_key)
    await callback.message.edit_text(
        "⚙️ <b>Edit Setting</b>\n\n"
        "Enter setting key to edit:\n\n"
        "Available keys: daily_bonus_min, daily_bonus_max, shortlink_cooldown,\n"
        "shortlink_reward_min, shortlink_reward_max, withdraw_min,\n"
        "referral_bonus, vip_shortlink_multiplier, vip_referral_bonus,\n"
        "vip_shortlink_cooldown",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Cancel", callback_data="admin_back")]])
    )

@dp.message(AdminState.waiting_setting_key)
async def edit_setting_key(message: Message, state: FSMContext):
    key = message.text.strip()
    await state.update_data(setting_key=key)
    await state.set_state(AdminState.waiting_setting_value)
    await message.answer(f"Enter new value for <code>{key}</code>:")

@dp.message(AdminState.waiting_setting_value)
async def edit_setting_value(message: Message, state: FSMContext):
    data = await state.get_data()
    key = data['setting_key']
    value = message.text.strip()
    
    update_setting(key, value)
    await state.clear()
    await message.answer(f"✅ Setting updated!\n\n{key} = {value}")

# User ID input handlers
@dp.message(AdminState.waiting_user_id)
async def admin_user_id_handler(message: Message, state: FSMContext):
    try:
        user_id = int(message.text)
        data = await state.get_data()
        action = data['action']
        
        if action == "balance":
            await state.update_data(target_user=user_id)
            await state.set_state(AdminState.waiting_balance_amount)
            await message.answer(f"💰 User ID: {user_id}\n\nEnter amount to add/subtract:\n(Use +100 for add, -50 for subtract)")
        
        elif action == "vip":
            user = get_user(user_id)
            if not user:
                await message.answer("❌ User not found!")
                await state.clear()
                return
            
            await state.update_data(target_user=user_id)
            await state.set_state(AdminState.waiting_vip_days)
            await message.answer(f"⭐ User: {user.get('first_name', user_id)}\nCurrent VIP: {'Active' if is_vip_active(user_id) else 'Inactive'}\n\nEnter VIP days to add (0 to remove):")
        
        elif action == "ban":
            user = get_user(user_id)
            if not user:
                await message.answer("❌ User not found!")
                await state.clear()
                return
            
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            new_status = 0 if user['is_banned'] else 1
            c.execute('UPDATE users SET is_banned = ? WHERE user_id = ?', (new_status, user_id))
            conn.commit()
            conn.close()
            
            status_text = "banned" if new_status else "unbanned"
            await message.answer(f"✅ User {status_text} successfully!")
            await state.clear()
        
    except ValueError:
        await message.answer("❌ Please enter a valid user ID!")

@dp.message(AdminState.waiting_balance_amount)
async def admin_balance_amount_handler(message: Message, state: FSMContext):
    try:
        amount_text = message.text.strip()
        if amount_text.startswith('+'):
            amount = int(amount_text[1:])
            add = True
        elif amount_text.startswith('-'):
            amount = int(amount_text[1:])
            add = False
        else:
            amount = int(amount_text)
            add = True
        
        data = await state.get_data()
        user_id = data['target_user']
        
        update_balance(user_id, amount, add)
        
        user = get_user(user_id)
        await message.answer(f"✅ Balance updated!\n\nUser: {user['first_name']}\nNew Balance: {user['balance']} coins")
        await state.clear()
        
    except ValueError:
        await message.answer("❌ Please enter a valid number!")

@dp.message(AdminState.waiting_vip_days)
async def admin_vip_days_handler(message: Message, state: FSMContext):
    try:
        days = int(message.text)
        data = await state.get_data()
        user_id = data['target_user']
        
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        
        if days == 0:
            c.execute('UPDATE users SET is_vip = 0, vip_expiry = NULL WHERE user_id = ?', (user_id,))
            await message.answer(f"✅ VIP removed from user!")
        else:
            user = get_user(user_id)
            current_expiry = user.get('vip_expiry')
            
            if current_expiry and datetime.fromisoformat(current_expiry) > datetime.now():
                new_expiry = datetime.fromisoformat(current_expiry) + timedelta(days=days)
            else:
                new_expiry = datetime.now() + timedelta(days=days)
            
            c.execute('UPDATE users SET is_vip = 1, vip_expiry = ? WHERE user_id = ?', 
                     (new_expiry.isoformat(), user_id))
            await message.answer(f"✅ VIP added!\n\nExpires: {new_expiry.strftime('%Y-%m-%d %H:%M')}")
        
        conn.commit()
        conn.close()
        await state.clear()
        
    except ValueError:
        await message.answer("❌ Please enter a valid number!")

# ==================== WEBAPP ====================
WEBAPP_HTML = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
    <title>EarnBot Dashboard</title>
    <style>
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: #fff;
            padding: 20px;
            min-height: 100vh;
        }
        
        .container {
            max-width: 500px;
            margin: 0 auto;
        }
        
        .header {
            text-align: center;
            padding: 20px 0;
        }
        
        .balance-card {
            background: rgba(255,255,255,0.1);
            backdrop-filter: blur(10px);
            border-radius: 20px;
            padding: 25px;
            margin-bottom: 20px;
            text-align: center;
            border: 1px solid rgba(255,255,255,0.2);
        }
        
        .balance-amount {
            font-size: 48px;
            font-weight: bold;
            margin: 10px 0;
        }
        
        .vip-badge {
            display: inline-block;
            background: linear-gradient(135deg, #f093fb 0%, #f5576c 100%);
            padding: 5px 15px;
            border-radius: 20px;
            font-size: 12px;
            font-weight: bold;
            margin-top: 10px;
        }
        
        .grid {
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 15px;
            margin-bottom: 20px;
        }
        
        .card {
            background: rgba(255,255,255,0.1);
            backdrop-filter: blur(10px);
            border-radius: 15px;
            padding: 20px;
            text-align: center;
            cursor: pointer;
            transition: transform 0.2s;
            border: 1px solid rgba(255,255,255,0.2);
        }
        
        .card:active {
            transform: scale(0.95);
        }
        
        .card-icon {
            font-size: 32px;
            margin-bottom: 10px;
        }
        
        .card-title {
            font-size: 14px;
            font-weight: 600;
        }
        
        .card-subtitle {
            font-size: 12px;
            opacity: 0.8;
            margin-top: 5px;
        }
        
        .stats {
            background: rgba(255,255,255,0.1);
            backdrop-filter: blur(10px);
            border-radius: 15px;
            padding: 20px;
            margin-bottom: 20px;
        }
        
        .stat-item {
            display: flex;
            justify-content: space-between;
            padding: 10px 0;
            border-bottom: 1px solid rgba(255,255,255,0.1);
        }
        
        .stat-item:last-child {
            border-bottom: none;
        }
        
        .stat-label {
            opacity: 0.8;
        }
        
        .stat-value {
            font-weight: bold;
        }
        
        .news-item {
            background: rgba(255,255,255,0.1);
            backdrop-filter: blur(10px);
            border-radius: 15px;
            padding: 15px;
            margin-bottom: 10px;
        }
        
        .news-title {
            font-weight: bold;
            margin-bottom: 5px;
        }
        
        .news-date {
            font-size: 10px;
            opacity: 0.6;
            margin-top: 5px;
        }
        
        button {
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            border: none;
            padding: 12px 24px;
            border-radius: 25px;
            font-size: 16px;
            font-weight: bold;
            cursor: pointer;
            width: 100%;
            margin-top: 10px;
        }
        
        button:active {
            transform: scale(0.98);
        }
        
        .nav-bar {
            position: fixed;
            bottom: 0;
            left: 0;
            right: 0;
            background: rgba(0,0,0,0.9);
            backdrop-filter: blur(10px);
            display: flex;
            justify-content: space-around;
            padding: 10px 20px;
            border-top: 1px solid rgba(255,255,255,0.1);
        }
        
        .nav-item {
            text-align: center;
            cursor: pointer;
            padding: 5px;
            flex: 1;
        }
        
        .nav-icon {
            font-size: 24px;
        }
        
        .nav-label {
            font-size: 10px;
            margin-top: 5px;
        }
        
        .content {
            margin-bottom: 80px;
        }
        
        .hidden {
            display: none;
        }
        
        @keyframes slideIn {
            from {
                transform: translateX(100%);
                opacity: 0;
            }
            to {
                transform: translateX(0);
                opacity: 1;
            }
        }
        
        .page {
            animation: slideIn 0.3s ease-out;
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>✨ EarnBot</h1>
            <p>Your Earning Dashboard</p>
        </div>
        
        <div class="content" id="content">
            <!-- Home Page -->
            <div id="home-page" class="page">
                <div class="balance-card">
                    <div>💰 Your Balance</div>
                    <div class="balance-amount" id="balance">0</div>
                    <div id="vip-status"></div>
                </div>
                
                <div class="grid">
                    <div class="card" onclick="navigateTo('earn')">
                        <div class="card-icon">💰</div>
                        <div class="card-title">Earn Money</div>
                        <div class="card-subtitle">Complete tasks</div>
                    </div>
                    <div class="card" onclick="navigateTo('tasks')">
                        <div class="card-icon">📋</div>
                        <div class="card-title">Tasks</div>
                        <div class="card-subtitle">Complete & earn</div>
                    </div>
                    <div class="card" onclick="navigateTo('wallet')">
                        <div class="card-icon">💳</div>
                        <div class="card-title">Wallet</div>
                        <div class="card-subtitle">Withdraw funds</div>
                    </div>
                    <div class="card" onclick="navigateTo('vip')">
                        <div class="card-icon">⭐</div>
                        <div class="card-title">VIP</div>
                        <div class="card-subtitle">Get benefits</div>
                    </div>
                </div>
                
                <div class="stats">
                    <h3>📊 Statistics</h3>
                    <div class="stat-item">
                        <span class="stat-label">Total Earned</span>
                        <span class="stat-value" id="total-earned">0</span>
                    </div>
                    <div class="stat-item">
                        <span class="stat-label">Total Withdrawn</span>
                        <span class="stat-value" id="total-withdrawn">0</span>
                    </div>
                    <div class="stat-item">
                        <span class="stat-label">Referrals</span>
                        <span class="stat-value" id="referrals">0</span>
                    </div>
                </div>
                
                <div class="stats">
                    <h3>📰 Latest News</h3>
                    <div id="news-list"></div>
                </div>
            </div>
            
            <!-- Earn Page -->
            <div id="earn-page" class="page hidden">
                <h2>💰 Earn Money</h2>
                <div class="grid">
                    <div class="card" onclick="startEarn('shortlink')">
                        <div class="card-icon">🔗</div>
                        <div class="card-title">Shortlink Tasks</div>
                        <div class="card-subtitle">Earn per click</div>
                    </div>
                    <div class="card" onclick="startEarn('tasks')">
                        <div class="card-icon">📱</div>
                        <div class="card-title">Sponsored Tasks</div>
                        <div class="card-subtitle">Complete offers</div>
                    </div>
                    <div class="card" onclick="startEarn('referral')">
                        <div class="card-icon">👥</div>
                        <div class="card-title">Refer & Earn</div>
                        <div class="card-subtitle">Invite friends</div>
                    </div>
                    <div class="card" onclick="startEarn('daily')">
                        <div class="card-icon">🎁</div>
                        <div class="card-title">Daily Bonus</div>
                        <div class="card-subtitle">Claim daily</div>
                    </div>
                </div>
                <button onclick="goBack()">Back to Home</button>
            </div>
            
            <!-- Tasks Page -->
            <div id="tasks-page" class="page hidden">
                <h2>📋 Available Tasks</h2>
                <div id="tasks-list"></div>
                <button onclick="goBack()">Back to Home</button>
            </div>
            
            <!-- Wallet Page -->
            <div id="wallet-page" class="page hidden">
                <h2>💳 Wallet</h2>
                <div class="balance-card">
                    <div>Available Balance</div>
                    <div class="balance-amount" id="wallet-balance">0</div>
                </div>
                <div class="stats">
                    <div class="stat-item">
                        <span class="stat-label">Total Earned</span>
                        <span class="stat-value" id="wallet-earned">0</span>
                    </div>
                    <div class="stat-item">
                        <span class="stat-label">Total Withdrawn</span>
                        <span class="stat-value" id="wallet-withdrawn">0</span>
                    </div>
                    <div class="stat-item">
                        <span class="stat-label">Min Withdrawal</span>
                        <span class="stat-value" id="min-withdraw">500</span>
                    </div>
                </div>
                <button onclick="withdraw()">💸 Request Withdrawal</button>
                <button onclick="goBack()" style="margin-top: 10px;">Back to Home</button>
            </div>
            
            <!-- VIP Page -->
            <div id="vip-page" class="page hidden">
                <h2>⭐ VIP Membership</h2>
                <div class="balance-card">
                    <div id="vip-status-page"></div>
                    <div id="vip-expiry"></div>
                </div>
                <div class="stats">
                    <h3>Benefits:</h3>
                    <div class="stat-item">
                        <span>💰 Shortlink Rewards</span>
                        <span>2x bonus</span>
                    </div>
                    <div class="stat-item">
                        <span>⏰ Cooldown Time</span>
                        <span>Reduced</span>
                    </div>
                    <div class="stat-item">
                        <span>👥 Referral Bonus</span>
                        <span>100 coins</span>
                    </div>
                    <div class="stat-item">
                        <span>🎁 Daily Bonus</span>
                        <span>1.5x</span>
                    </div>
                </div>
                <button onclick="buyVIP(7)">⭐ Buy 7 Days (100 Stars)</button>
                <button onclick="buyVIP(30)">⭐ Buy 30 Days (300 Stars)</button>
                <button onclick="buyVIP(90)">⭐ Buy 90 Days (750 Stars)</button>
                <button onclick="goBack()" style="margin-top: 10px;">Back to Home</button>
            </div>
        </div>
        
        <div class="nav-bar">
            <div class="nav-item" onclick="navigateTo('home')">
                <div class="nav-icon">🏠</div>
                <div class="nav-label">Home</div>
            </div>
            <div class="nav-item" onclick="navigateTo('earn')">
                <div class="nav-icon">💰</div>
                <div class="nav-label">Earn</div>
            </div>
            <div class="nav-item" onclick="navigateTo('tasks')">
                <div class="nav-icon">📋</div>
                <div class="nav-label">Tasks</div>
            </div>
            <div class="nav-item" onclick="navigateTo('wallet')">
                <div class="nav-icon">💳</div>
                <div class="nav-label">Wallet</div>
            </div>
            <div class="nav-item" onclick="navigateTo('vip')">
                <div class="nav-icon">⭐</div>
                <div class="nav-label">VIP</div>
            </div>
        </div>
    </div>
    
    <script>
        let userData = {};
        let tasks = [];
        
        // Initialize Telegram WebApp
        const tg = window.Telegram.WebApp;
        tg.ready();
        tg.expand();
        
        // Get user data from initData
        const initData = tg.initDataUnsafe;
        const userId = initData.user?.id;
        
        // Load user data
        async function loadUserData() {
            try {
                const response = await fetch(`/api/user/${userId}`);
                userData = await response.json();
                updateUI();
            } catch(e) {
                console.error('Error loading user data:', e);
            }
        }
        
        // Load tasks
        async function loadTasks() {
            try {
                const response = await fetch('/api/tasks');
                tasks = await response.json();
                displayTasks();
            } catch(e) {
                console.error('Error loading tasks:', e);
            }
        }
        
        // Load news
        async function loadNews() {
            try {
                const response = await fetch('/api/news');
                const news = await response.json();
                displayNews(news);
            } catch(e) {
                console.error('Error loading news:', e);
            }
        }
        
        function updateUI() {
            // Update balances
            document.getElementById('balance').innerText = userData.balance || 0;
            document.getElementById('wallet-balance').innerText = userData.balance || 0;
            document.getElementById('total-earned').innerText = userData.total_earned || 0;
            document.getElementById('total-withdrawn').innerText = userData.total_withdrawn || 0;
            document.getElementById('wallet-earned').innerText = userData.total_earned || 0;
            document.getElementById('wallet-withdrawn').innerText = userData.total_withdrawn || 0;
            document.getElementById('referrals').innerText = userData.referrals || 0;
            
            // VIP status
            const isVip = userData.is_vip;
            const vipStatus = document.getElementById('vip-status');
            const vipStatusPage = document.getElementById('vip-status-page');
            const vipExpiry = document.getElementById('vip-expiry');
            
            if (isVip) {
                vipStatus.innerHTML = '<div class="vip-badge">⭐ VIP Active</div>';
                vipStatusPage.innerHTML = '<div class="vip-badge">⭐ VIP Active</div>';
                if (userData.vip_expiry) {
                    vipExpiry.innerHTML = `Expires: ${new Date(userData.vip_expiry).toLocaleDateString()}`;
                }
            } else {
                vipStatus.innerHTML = '<div class="vip-badge" style="background: #666;">❌ VIP Inactive</div>';
                vipStatusPage.innerHTML = '<div class="vip-badge" style="background: #666;">❌ VIP Inactive</div>';
                vipExpiry.innerHTML = 'Upgrade to VIP for exclusive benefits!';
            }
        }
        
        function displayTasks() {
            const tasksContainer = document.getElementById('tasks-list');
            if (!tasksContainer) return;
            
            if (tasks.length === 0) {
                tasksContainer.innerHTML = '<p>No tasks available</p>';
                return;
            }
            
            let html = '';
            for (const task of tasks) {
                html += `
                    <div class="card" onclick="completeTask(${task.id})">
                        <div class="card-icon">📌</div>
                        <div class="card-title">${task.title}</div>
                        <div class="card-subtitle">Reward: ${task.reward} coins</div>
                        <div class="card-subtitle">${task.description.substring(0, 50)}...</div>
                    </div>
                `;
            }
            tasksContainer.innerHTML = html;
        }
        
        function displayNews(news) {
            const newsContainer = document.getElementById('news-list');
            if (!newsContainer || news.length === 0) {
                newsContainer.innerHTML = '<p>No news available</p>';
                return;
            }
            
            let html = '';
            for (const item of news.slice(0, 3)) {
                html += `
                    <div class="news-item">
                        <div class="news-title">${item.title}</div>
                        <div>${item.content}</div>
                        <div class="news-date">${new Date(item.date).toLocaleDateString()}</div>
                    </div>
                `;
            }
            newsContainer.innerHTML = html;
        }
        
        function navigateTo(page) {
            // Hide all pages
            document.querySelectorAll('.page').forEach(p => p.classList.add('hidden'));
            
            // Show selected page
            if (page === 'home') {
                document.getElementById('home-page').classList.remove('hidden');
                loadUserData();
                loadNews();
            } else if (page === 'earn') {
                document.getElementById('earn-page').classList.remove('hidden');
            } else if (page === 'tasks') {
                document.getElementById('tasks-page').classList.remove('hidden');
                loadTasks();
            } else if (page === 'wallet') {
                document.getElementById('wallet-page').classList.remove('hidden');
                loadUserData();
            } else if (page === 'vip') {
                document.getElementById('vip-page').classList.remove('hidden');
                loadUserData();
            }
        }
        
        function goBack() {
            navigateTo('home');
        }
        
        function startEarn(type) {
            if (type === 'shortlink') {
                tg.sendData(JSON.stringify({ action: 'shortlink' }));
            } else if (type === 'referral') {
                tg.sendData(JSON.stringify({ action: 'referral' }));
            } else if (type === 'daily') {
                tg.sendData(JSON.stringify({ action: 'daily_bonus' }));
            }
        }
        
        function completeTask(taskId) {
            tg.sendData(JSON.stringify({ action: 'complete_task', task_id: taskId }));
        }
        
        function withdraw() {
            const minWithdraw = parseInt(document.getElementById('min-withdraw').innerText);
            const balance = parseInt(document.getElementById('wallet-balance').innerText);
            
            if (balance < minWithdraw) {
                tg.showAlert(`Minimum withdrawal is ${minWithdraw} coins!`);
                return;
            }
            
            const amount = prompt('Enter amount to withdraw:', minWithdraw);
            if (amount && !isNaN(amount) && amount >= minWithdraw && amount <= balance) {
                tg.sendData(JSON.stringify({ action: 'withdraw', amount: parseInt(amount) }));
            }
        }
        
        function buyVIP(days) {
            tg.sendData(JSON.stringify({ action: 'buy_vip', days: days }));
        }
        
        // Handle data from bot
        tg.onEvent('mainButtonClicked', () => {
            tg.sendData(JSON.stringify({ action: 'close' }));
        });
        
        // Load initial data
        loadUserData();
        loadNews();
        
        // Set interval to refresh data
        setInterval(loadUserData, 30000);
    </script>
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
</body>
</html>
'''

# ==================== WEBAPP HANDLER ====================
@dp.message(F.web_app_data)
async def web_app_handler(message: Message):
    data = json.loads(message.web_app_data.data)
    action = data.get('action')
    user_id = message.from_user.id
    
    if action == 'shortlink':
        await shortlink_earn_callback(message)
    elif action == 'referral':
        await referrals_menu_callback(message)
    elif action == 'daily_bonus':
        await daily_bonus_callback(message)
    elif action == 'complete_task':
        task_id = data.get('task_id')
        # Handle task completion
        pass
    elif action == 'withdraw':
        amount = data.get('amount')
        # Handle withdrawal
        pass
    elif action == 'buy_vip':
        days = data.get('days')
        # Handle VIP purchase
        pass

# ==================== MAIN ====================
async def main():
    print("🤖 Starting EarnBot...")
    print("✅ Bot is running!")
    print("📱 WebApp available")
    
    # Start polling
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
