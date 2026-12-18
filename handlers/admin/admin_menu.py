import html
import logging
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from config import settings
from database.repositories.folder_repo import FolderRepository
from database.repositories.subscription_repo import SubscriptionRepository
from database.repositories.payment_repo import PaymentRepository
from database.repositories.user_repo import UserRepository
from database.repositories.settings_repo import SettingsRepository
from services.invite_service import InviteService
from keyboards.admin_kb import (
    build_admin_main_keyboard,
    build_admin_join_promo_keyboard,
    build_admin_promo_delay_keyboard,
    build_admin_payment_methods_keyboard
)

logger = logging.getLogger(__name__)

router = Router(name="admin_menu_router")


class AdminSettingsStates(StatesGroup):
    waiting_for_header = State()
    waiting_for_header_image = State()
    waiting_for_join_promo_text = State()
    waiting_for_join_promo_banner = State()


def is_admin(user_id: int) -> bool:
    return user_id in settings.ADMIN_IDS


async def build_status_dashboard_text() -> str:
    """Builds comprehensive real-time statistics for /status and /admin."""
    total_users = await UserRepository.get_user_count()
    total_demos_claimed = await UserRepository.get_total_demo_claimed_count()
    active_demos = await SubscriptionRepository.get_active_demo_count()
    active_premium = await SubscriptionRepository.get_active_premium_count()
    total_subs_all = await SubscriptionRepository.get_total_subscriptions_count()
    expired_subs = await SubscriptionRepository.get_expired_subscriptions_count()

    folders = await FolderRepository.get_all_folders()
    active_folders = sum(1 for f in folders if f.get("is_active", True))

    revenue_stats = await PaymentRepository.get_total_revenue_stats()
    total_revenue_inr = revenue_stats.get("INR", 0.0)
    total_paid_orders = await PaymentRepository.get_paid_count()

    promo_settings = await SettingsRepository.get_join_promo_settings()
    promo_status = "🟢 Enabled (Active)" if promo_settings.get("enabled", True) else "🔴 Disabled (Off)"
    delay_sec = int(promo_settings.get("delay_seconds", 0))
    delay_lbl = "Instant" if delay_sec == 0 else f"{delay_sec}s" if delay_sec < 60 else f"{delay_sec // 60}m"

    rzp_status = "🟢 Active" if settings.RAZORPAY_KEY_ID else "⚪ Not Configured"
    pp_status = "🟢 Active" if settings.PAYPAL_CLIENT_ID else "⚪ Not Configured"

    return (
        "📊 <b>Bot Real-Time Status & Analytics</b>\n\n"
        "👥 <b>User & Subscription Metrics:</b>\n"
        f"• 👤 <b>Total Registered Users:</b> <code>{total_users:,}</code>\n"
        f"• 👑 <b>Active Premium Subscribers:</b> <code>{active_premium:,}</code>\n"
        f"• 🎁 <b>Total Free Demos Claimed:</b> <code>{total_demos_claimed:,}</code>\n"
        f"• ⚡ <b>Demos Active Right Now:</b> <code>{active_demos:,}</code>\n"
        f"• ⌛ <b>Expired Subscribers:</b> <code>{expired_subs:,}</code>\n"
        f"• 📦 <b>All-Time Subscriptions:</b> <code>{total_subs_all:,}</code>\n\n"
        "📁 <b>Courses & Catalogs:</b>\n"
        f"• <b>Total Courses / Folders:</b> <code>{len(folders)}</code>\n"
        f"• <b>Active Visible Courses:</b> <code>{active_folders}</code>\n\n"
        "💰 <b>Financial Performance:</b>\n"
        f"• <b>Total Revenue (INR):</b> ₹<code>{total_revenue_inr:,.2f}</code>\n"
        f"• <b>Total Paid Orders:</b> <code>{total_paid_orders:,}</code>\n\n"
        "🌐 <b>Promotion & Gateway Status:</b>\n"
        f"• <b>Join Request Promo:</b> <code>{promo_status}</code> (Delay: <code>{delay_lbl}</code>)\n"
        f"• <b>Razorpay UPI QR:</b> <code>{rzp_status}</code>\n"
        f"• <b>PayPal:</b> <code>{pp_status}</code>\n"
        "• <b>Telegram Stars:</b> <code>🟢 Active</code>\n"
        "• <b>Manual UPI & Crypto:</b> <code>🟢 Active</code>"
    )


@router.message(Command("status"))
async def cmd_status(message: Message):
    """Real-time system status command."""
    if not is_admin(message.from_user.id):
        await message.reply("⛔ Unauthorized access.")
        return

    text = await build_status_dashboard_text()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🔄 Refresh Status", callback_data="adm_refresh_status"),
            InlineKeyboardButton(text="📢 Broadcast", callback_data="adm_broadcast")
        ],
        [
            InlineKeyboardButton(text="👑 Admin Dashboard", callback_data="adm_main_menu"),
            InlineKeyboardButton(text="👥 Subscribers", callback_data="adm_subscribers")
        ]
    ])
    await message.reply(text, reply_markup=kb)


@router.callback_query(F.data == "adm_refresh_status")
async def cb_refresh_status(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return
    text = await build_status_dashboard_text()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🔄 Refresh Status", callback_data="adm_refresh_status"),
            InlineKeyboardButton(text="📢 Broadcast", callback_data="adm_broadcast")
        ],
        [
            InlineKeyboardButton(text="👑 Admin Dashboard", callback_data="adm_main_menu"),
            InlineKeyboardButton(text="👥 Subscribers", callback_data="adm_subscribers")
        ]
    ])
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except Exception:
        pass
    await callback.answer("Status refreshed!")


@router.message(Command("admin"))
async def cmd_admin(message: Message):
    """Admin dashboard command."""
    if not is_admin(message.from_user.id):
        await message.reply("⛔ Unauthorized access.")
        return

    total_folders = len(await FolderRepository.get_all_folders())
    total_users = await UserRepository.get_user_count()
    active_premium = await SubscriptionRepository.get_active_premium_count()
    total_demos = await UserRepository.get_total_demo_claimed_count()
    revenue_stats = await PaymentRepository.get_total_revenue_stats()
    total_revenue = revenue_stats.get("INR", 0.0)

    text = (
        "👑 <b>Admin Control Dashboard</b>\n\n"
        f"📁 <b>Total Courses / Folders:</b> <code>{total_folders}</code>\n"
        f"👑 <b>Active Premium Subscribers:</b> <code>{active_premium}</code>\n"
        f"🎁 <b>Total Demos Claimed:</b> <code>{total_demos}</code>\n"
        f"👤 <b>Total Registered Users:</b> <code>{total_users}</code>\n"
        f"💰 <b>Total Recorded Revenue:</b> ₹<code>{total_revenue:,.2f}</code>\n\n"
        "<i>Select an option below to manage courses, broadcast, promo & pricing:</i>"
    )

    await message.reply(text, reply_markup=build_admin_main_keyboard())


@router.callback_query(F.data == "adm_main_menu")
async def cb_adm_main_menu(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return

    if state:
        await state.clear()
    total_folders = len(await FolderRepository.get_all_folders())
    total_users = await UserRepository.get_user_count()
    active_premium = await SubscriptionRepository.get_active_premium_count()
    total_demos = await UserRepository.get_total_demo_claimed_count()
    revenue_stats = await PaymentRepository.get_total_revenue_stats()
    total_revenue = revenue_stats.get("INR", 0.0)

    text = (
        "👑 <b>Admin Control Dashboard</b>\n\n"
        f"📁 <b>Total Courses / Folders:</b> <code>{total_folders}</code>\n"
        f"👑 <b>Active Premium Subscribers:</b> <code>{active_premium}</code>\n"
        f"🎁 <b>Total Demos Claimed:</b> <code>{total_demos}</code>\n"
        f"👤 <b>Total Registered Users:</b> <code>{total_users}</code>\n"
        f"💰 <b>Total Recorded Revenue:</b> ₹<code>{total_revenue:,.2f}</code>\n\n"
        "<i>Select an option below to manage courses, broadcast, promo & pricing:</i>"
    )

    try:
        await callback.message.edit_text(text, reply_markup=build_admin_main_keyboard())
    except Exception:
        await callback.message.reply(text, reply_markup=build_admin_main_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm_subscribers")
async def cb_adm_subscribers(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return

    active_subs = await SubscriptionRepository.get_all_active_subscriptions()
    if not active_subs:
        await callback.answer("No active subscribers currently.", show_alert=True)
        return

    lines = ["👥 <b>Active Subscribers:</b>\n"]
    for s in active_subs[:25]:
        v = s.get("valid_until")
        v_str = v.strftime("%d %b %Y") if v else "N/A"
        joined_icon = "✅ Joined" if s.get("invite_used") else "⏳ Not Joined"
        lines.append(
            f"• User <code>{s.get('user_id')}</code> (@{s.get('username') or 'N/A'})\n"
            f"  Course: <b>{s.get('folder_title')}</b> ({s.get('plan_label')})\n"
            f"  Status: {joined_icon} | Expiry: <code>{v_str}</code>\n"
        )

    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Back", callback_data="adm_main_menu")]
    ])
    await callback.message.reply("\n".join(lines), reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "adm_payments")
async def cb_adm_payments(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return

    payments = await PaymentRepository.get_recent_payments(limit=15)
    if not payments:
        await callback.answer("No payments recorded yet.", show_alert=True)
        return

    lines = ["💰 <b>Latest 15 Transactions:</b>\n"]
    for p in payments:
        st = "🟢 Paid" if p.get("status") == "paid" else "🟡 Pending"
        amt = p.get("amount", 0)
        curr = p.get("currency", "INR")
        gw = p.get("gateway", "N/A")
        lines.append(
            f"• <code>{p.get('pay_ref')}</code> | User: <code>{p.get('user_id')}</code>\n"
            f"  {st} | {amt} {curr} ({gw})\n"
        )

    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Back", callback_data="adm_main_menu")]
    ])
    await callback.message.reply("\n".join(lines), reply_markup=kb)
    await callback.answer()


# ==========================================
# Settings & Catalog Header Editor
# ==========================================

@router.callback_query(F.data == "adm_settings")
async def cb_adm_settings(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return

    current_header = await SettingsRepository.get_catalog_header()
    header_image = await SettingsRepository.get_catalog_header_image()
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    kb_rows = [
        [InlineKeyboardButton(text="✏️ Change Catalog Header Text", callback_data="adm_edit_header")],
        [InlineKeyboardButton(text="🖼️ Change Store Header Image" if header_image else "🖼️ Set Store Header Image", callback_data="adm_edit_header_img")],
    ]
    if header_image:
        kb_rows.append([InlineKeyboardButton(text="🗑️ Remove Header Image", callback_data="adm_del_header_img")])
    kb_rows.append([InlineKeyboardButton(text="🔙 Back to Dashboard", callback_data="adm_main_menu")])
    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)

    img_status = "✅ Set" if header_image else "❌ Not Set"
    text = (
        "⚙️ <b>Bot Settings & Store Header</b>\n\n"
        f"🖼️ <b>Header Image:</b> {img_status}\n"
        f"<b>Current Catalog Header Text:</b>\n"
        f"<blockquote>{current_header}</blockquote>\n\n"
        "Tap below to modify the header text or image shown on /start & Product List."
    )
    await callback.message.reply(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "adm_edit_header")
async def cb_adm_edit_header(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return

    await state.set_state(AdminSettingsStates.waiting_for_header)
    await callback.message.reply("📝 <b>Send the new catalog header text for /start (supports HTML):</b>")
    await callback.answer()


@router.message(AdminSettingsStates.waiting_for_header)
async def process_new_header(message: Message, state: FSMContext):
    new_header = message.html_text or message.text
    await SettingsRepository.set_catalog_header(new_header)
    await state.clear()
    await message.reply("✅ <b>Catalog header updated successfully!</b>\nTest it by sending /start.")


@router.callback_query(F.data == "adm_edit_header_img")
async def cb_adm_edit_header_img(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return

    await state.set_state(AdminSettingsStates.waiting_for_header_image)
    await callback.message.reply(
        "🖼️ <b>Send Store Header Image</b>\n\n"
        "Send a photo to display at the top of /start & Product List.\n"
        "<i>(Note: If you set an image, keep Header Text under 1024 characters for Telegram photo captions. Send <b>remove</b> to clear or <b>cancel</b> to abort.)</i>"
    )
    await callback.answer()


@router.message(AdminSettingsStates.waiting_for_header_image)
async def process_new_header_image(message: Message, state: FSMContext):
    if message.photo:
        file_id = message.photo[-1].file_id
        await SettingsRepository.set_catalog_header_image(file_id)
        await state.clear()
        await message.reply("✅ <b>Store header image updated successfully!</b>\nTest it by sending /start.")
        return

    txt = (message.text or "").strip().lower()
    if txt in ("remove", "clear", "none"):
        await SettingsRepository.set_catalog_header_image(None)
        await state.clear()
        await message.reply("🗑️ <b>Store header image removed!</b>")
        return
    if txt == "cancel":
        await state.clear()
        await message.reply("❌ Cancelled.")
        return

    await message.reply("⚠️ Please send a <b>Photo</b> (image), or type <b>remove</b> / <b>cancel</b>.")


@router.callback_query(F.data == "adm_del_header_img")
async def cb_adm_del_header_img(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return
    await SettingsRepository.set_catalog_header_image(None)
    await callback.answer("Header image removed!", show_alert=True)
    await cb_adm_settings(callback)


# ==========================================
# Payment Methods ON/OFF Manager
# ==========================================

@router.callback_query(F.data == "adm_pay_methods")
async def cb_adm_pay_methods(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return

    status = await SettingsRepository.get_payment_methods_status()
    kb = build_admin_payment_methods_keyboard(status)
    text = (
        "💳 <b>Payment Methods Manager (ON / OFF)</b>\n\n"
        "Tap any payment method below to enable or disable it.\n"
        "<i>Disabled methods are completely hidden from users on checkout!</i>"
    )
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except Exception:
        await callback.message.reply(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("adm_toggle_pay:"))
async def cb_adm_toggle_pay(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return

    method_key = callback.data.split(":", 1)[1].strip()
    if method_key not in ("upiqr", "stars", "paypal", "crypto"):
        await callback.answer("Invalid payment method.", show_alert=True)
        return

    new_state = await SettingsRepository.toggle_payment_method(method_key)
    status = await SettingsRepository.get_payment_methods_status()
    kb = build_admin_payment_methods_keyboard(status)
    try:
        await callback.message.edit_reply_markup(reply_markup=kb)
    except Exception:
        pass
    await callback.answer(f"{method_key.upper()} is now {'ON 🟢' if new_state else 'OFF 🔴'}")


@router.message(Command("checkgroups"))
async def cmd_check_groups(message: Message):
    """Admin command: fetch live Telegram group/channel names and check duplicates for all courses."""
    if not is_admin(message.from_user.id):
        await message.reply("⛔ Unauthorized access.")
        return

    wait_msg = await message.reply("⏳ <i>Fetching live Telegram group/channel names...</i>")
    folders = await FolderRepository.get_all_folders(only_active=False)
    lines = ["📋 <b>Courses & Telegram Group Names</b>\n"]
    seen_cids = {}

    for idx, f in enumerate(folders, start=1):
        title = html.escape(f.get("title", "Course"))
        fid = f.get("folder_id", "")
        active_badge = "🟢" if f.get("is_active", True) else "🔴"
        if f.get("is_combo"):
            lines.append(f"{idx}. {active_badge} <b>{title}</b> (<code>{fid}</code>)\n   🎁 <i>Combo Plan ({len(f.get('combo_folder_ids', []))} courses)</i>")
            continue

        cid = f.get("target_chat_id")
        if not cid or int(cid) in (0, -1000000000000):
            lines.append(f"{idx}. {active_badge} <b>{title}</b> (<code>{fid}</code>)\n   ⚠️ <i>No Target Chat ID set</i>")
            continue

        cid_int = int(cid)
        seen_cids.setdefault(cid_int, []).append(title)
        try:
            chat = await message.bot.get_chat(cid_int)
            cname = html.escape(getattr(chat, "title", None) or getattr(chat, "full_name", None) or str(cid_int))
            lines.append(f"{idx}. {active_badge} <b>{title}</b>\n   📢 Group: <b>{cname}</b> (<code>{cid_int}</code>)")
        except Exception as e:
            lines.append(f"{idx}. {active_badge} <b>{title}</b>\n   ❌ <code>{cid_int}</code> — {html.escape(str(e)[:80])}")

    dups = {cid: titles for cid, titles in seen_cids.items() if len(titles) > 1}
    if dups:
        lines.append("\n⚠️ <b>Duplicates Found:</b>")
        for cid, titles in dups.items():
            lines.append(f"• <code>{cid}</code> → {', '.join(titles)}")
    else:
        lines.append("\n✅ <b>No duplicate chat IDs!</b>")

    await wait_msg.edit_text("\n".join(lines))


@router.message(Command("relink"))
async def cmd_relink_user(message: Message):
    """
    Admin command: /relink <user_id>
    Unbans the user if needed, generates fresh invite links for all their active
    (non-expired) subscriptions, and sends the links to both user DM and admin.
    """
    if not is_admin(message.from_user.id):
        await message.reply("⛔ Unauthorized access.")
        return

    parts = (message.text or "").strip().split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.reply("ℹ️ Usage: <code>/relink &lt;user_id&gt;</code>\nExample: <code>/relink 6687321278</code>")
        return

    target_uid = int(parts[1])
    active_subs = await SubscriptionRepository.get_user_active_subscriptions(target_uid)
    if not active_subs:
        await message.reply(f"❌ User <code>{target_uid}</code> has no active subscriptions.")
        return

    wait_msg = await message.reply(f"🔄 <i>Unbanning & generating fresh invite link(s) for</i> <code>{target_uid}</code>...")
    new_links = []
    errors = []

    for sub in active_subs:
        cid = sub.get("target_chat_id")
        sub_id = sub.get("subscription_id")
        title = sub.get("folder_title") or "Course"
        if not cid or int(cid) in (0, -1000000000000):
            continue
        try:
            await SubscriptionRepository._collection().update_one(
                {"subscription_id": sub_id},
                {"$set": {"invite_used": False}}
            )
            link = await InviteService.generate_user_invite_link(
                bot=message.bot,
                chat_id=int(cid),
                user_id=target_uid,
                subscription_id=sub_id
            )
            new_links.append((title, link))
        except Exception as e:
            errors.append(f"{title}: {e}")

    if not new_links:
        await wait_msg.edit_text("❌ Could not generate links:\n" + "\n".join(errors))
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"🚀 Join {t[:28]}", url=lnk)] for t, lnk in new_links
    ])
    links_txt = "\n".join(f"• <b>{html.escape(t)}:</b> {lnk}" for t, lnk in new_links)

    dm_status = "✅ Sent to user DM"
    try:
        await message.bot.send_message(
            chat_id=target_uid,
            text=(
                "🔗 <b>Fresh Access Link(s) Ready!</b>\n\n"
                f"{links_txt}\n\n"
                "👇 Tap the button below to join immediately:"
            ),
            reply_markup=kb,
            disable_web_page_preview=True
        )
    except Exception as e:
        dm_status = f"⚠️ Could not DM user ({e}) — forward link manually"

    err_block = ("\n\n⚠️ <b>Errors:</b>\n" + "\n".join(errors)) if errors else ""
    await wait_msg.edit_text(
        f"✅ <b>Relink Complete for</b> <code>{target_uid}</code>\n"
        f"📩 <b>DM Status:</b> {dm_status}\n\n"
        f"{links_txt}{err_block}",
        disable_web_page_preview=True
    )


@router.message(Command("resetdemo"))
async def cmd_reset_demo(message: Message):
    """Admin command to reset lifetime demo for a user: /resetdemo <user_id>"""
    if not is_admin(message.from_user.id):
        await message.reply("⛔ Unauthorized access.")
        return

    parts = message.text.strip().split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.reply("ℹ️ Usage: <code>/resetdemo &lt;user_id&gt; [folder_id]</code>\n(If folder_id is omitted, demo access is reset across all courses).")
        return

    target_user_id = int(parts[1])
    folder_id = parts[2].strip() if len(parts) > 2 else None
    await UserRepository.reset_demo(target_user_id, folder_id=folder_id)
    scope = f"for course <code>{folder_id}</code>" if folder_id else "for all courses"
    await message.reply(f"✅ Demo usage reset {scope} for user <code>{target_user_id}</code>! They can now claim the free demo again.")


# ==========================================
# Join Request Promo Configuration
# ==========================================

@router.callback_query(F.data == "adm_join_promo")
async def cb_adm_join_promo(callback: CallbackQuery, state: FSMContext = None):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return
    if state:
        await state.clear()
    promo = await SettingsRepository.get_join_promo_settings()
    st = "🟢 Enabled (Active)" if promo.get("enabled", True) else "🔴 Disabled (Off)"
    delay_sec = int(promo.get("delay_seconds", 0))
    if delay_sec <= 0:
        delay_display = "⚡ Instant (0 sec)"
    elif delay_sec < 60:
        delay_display = f"⏱️ {delay_sec} Seconds"
    else:
        delay_display = f"⏱️ {delay_sec // 60} Minutes"
    banner_st = "✅ Photo Attached" if promo.get("banner_file_id") else "❌ No Photo (Text Only)"

    text = (
        "📣 <b>Join Request Welcome Promotion Setup</b>\n\n"
        "When the bot is added as an Admin in external channels/groups, "
        "it detects users who send a join request and delivers your customized promotional DM showcasing what you offer!\n\n"
        f"• <b>Promo Status:</b> <code>{st}</code>\n"
        f"• <b>Send Delay Interval:</b> <code>{delay_display}</code>\n"
        f"• <b>Banner Media:</b> <code>{banner_st}</code>\n\n"
        "📝 <b>Current Message Template:</b>\n"
        f"<blockquote>{promo.get('text', '')[:350]}...</blockquote>\n\n"
        "<i>Use buttons below to customize or toggle features:</i>"
    )
    try:
        await callback.message.edit_text(text, reply_markup=build_admin_join_promo_keyboard(promo))
    except Exception:
        await callback.message.reply(text, reply_markup=build_admin_join_promo_keyboard(promo))
    await callback.answer()


@router.callback_query(F.data == "adm_jp_toggle_enabled")
async def cb_adm_jp_toggle_enabled(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    promo = await SettingsRepository.get_join_promo_settings()
    new_val = not promo.get("enabled", True)
    await SettingsRepository.set_join_promo_setting("enabled", new_val)
    await callback.answer(f"Join Promo is now {'Enabled' if new_val else 'Disabled'}!")
    await cb_adm_join_promo(callback, state=None)


@router.callback_query(F.data == "adm_jp_select_delay")
async def cb_adm_jp_select_delay(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    text = (
        "⏱️ <b>Set Join Request Promo Delay Interval</b>\n\n"
        "How much time should the bot wait before sending the promotional message to the user who requested to join?\n\n"
        "• <b>Instant:</b> Sends immediately when they tap Join\n"
        "• <b>Delay (30s - 10m):</b> Waits the specified interval before sending the offer DM\n\n"
        "👇 <i>Select an interval below:</i>"
    )
    await callback.message.edit_text(text, reply_markup=build_admin_promo_delay_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("adm_jp_setdelay:"))
async def cb_adm_jp_setdelay(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    sec = int(callback.data.split(":")[1])
    await SettingsRepository.set_join_promo_setting("delay_seconds", sec)
    lbl = "Instant" if sec == 0 else f"{sec}s" if sec < 60 else f"{sec // 60}m"
    await callback.answer(f"Promo delay set to: {lbl}!")
    await cb_adm_join_promo(callback, state=None)


@router.callback_query(F.data == "adm_jp_edit_text")
async def cb_adm_jp_edit_text(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(AdminSettingsStates.waiting_for_join_promo_text)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Cancel", callback_data="adm_join_promo")]
    ])
    await callback.message.reply(
        "📝 <b>Edit Join Request Promotional Message</b>\n\n"
        "Send the new text you want users to receive when they join your external channels.\n\n"
        "💡 <b>Available Placeholders:</b>\n"
        "• <code>{name}</code> - User's name\n"
        "• <code>{channel}</code> - Channel/Group title\n\n"
        "• Supports HTML formatting (bold, italic, code, quotes).",
        reply_markup=kb
    )
    await callback.answer()


@router.message(AdminSettingsStates.waiting_for_join_promo_text)
async def process_join_promo_text(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    new_text = message.html_text or message.text
    await SettingsRepository.set_join_promo_setting("text", new_text)
    await state.clear()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Back to Promo Setup", callback_data="adm_join_promo")]
    ])
    await message.reply("✅ <b>Promotional message updated successfully!</b>", reply_markup=kb)


@router.callback_query(F.data == "adm_jp_set_banner")
async def cb_adm_jp_set_banner(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(AdminSettingsStates.waiting_for_join_promo_banner)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Cancel", callback_data="adm_join_promo")]
    ])
    await callback.message.reply(
        "🖼️ <b>Upload Promotional Banner Photo</b>\n\n"
        "Please send a photo to be attached to the welcome promo message.",
        reply_markup=kb
    )
    await callback.answer()


@router.message(AdminSettingsStates.waiting_for_join_promo_banner)
async def process_join_promo_banner(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.photo:
        await message.reply("❌ Please send a valid photo or tap Cancel:")
        return
    photo_id = message.photo[-1].file_id
    await SettingsRepository.set_join_promo_setting("banner", photo_id)
    await state.clear()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Back to Promo Setup", callback_data="adm_join_promo")]
    ])
    await message.reply("✅ <b>Promotional banner photo updated successfully!</b>", reply_markup=kb)


@router.callback_query(F.data == "adm_jp_del_banner")
async def cb_adm_jp_del_banner(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await SettingsRepository.set_join_promo_setting("banner", None)
    await callback.answer("Banner photo removed!")
    await cb_adm_join_promo(callback, state=None)


@router.callback_query(F.data == "adm_jp_preview")
async def cb_adm_jp_preview(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    promo = await SettingsRepository.get_join_promo_settings()
    bot_user = await callback.bot.get_me()
    bot_username = bot_user.username or settings.BOT_USERNAME
    name = html.escape(callback.from_user.first_name or "Friend")
    text = promo.get("text", "").replace("{name}", name).replace("{channel}", "Sample Channel")

    promo_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛍️ Explore All Courses & VIP Access", url=f"https://t.me/{bot_username}?start=catalog")],
        [InlineKeyboardButton(text="💬 Contact Support", url=f"https://t.me/{settings.SUPPORT_USERNAME}")]
    ])
    banner_id = promo.get("banner_file_id")
    if banner_id:
        await callback.message.reply_photo(photo=banner_id, caption=text, reply_markup=promo_kb)
    else:
        await callback.message.reply(text=text, reply_markup=promo_kb, disable_web_page_preview=True)
    await callback.answer("Sent preview above!")


@router.callback_query(F.data == "adm_test_payment")
async def cb_adm_test_payment(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return
    from handlers.payments import cmd_simulate_payment
    await cmd_simulate_payment(callback.message)
    await callback.answer()
