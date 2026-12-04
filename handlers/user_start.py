import logging
from aiogram import Router, F
from aiogram.types import (
    Message,
    CallbackQuery,
    InputMediaPhoto,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)
from aiogram.filters import CommandStart, Command
from database.repositories.user_repo import UserRepository
from database.repositories.folder_repo import FolderRepository
from database.repositories.settings_repo import SettingsRepository
from database.repositories.subscription_repo import SubscriptionRepository
from keyboards.user_kb import (
    build_catalog_keyboard,
    build_folder_details_keyboard,
    build_main_reply_keyboard
)

logger = logging.getLogger(__name__)

router = Router(name="user_start_router")


async def render_catalog_view(target: Message | CallbackQuery, user_id: int):
    """Render the main store / catalog view matching Screenshot 1."""
    header_text = await SettingsRepository.get_catalog_header()
    header_image = await SettingsRepository.get_catalog_header_image()
    folders = await FolderRepository.get_all_folders(only_active=True)

    if not folders:
        empty_text = (
            "🛍️ <b>Course & Premium Content Store</b>\n\n"
            "Currently there are no active courses available.\n"
            "Please check back shortly or contact our administrator!"
        )
        if isinstance(target, CallbackQuery):
            await target.message.edit_text(empty_text)
            await target.answer()
        else:
            await target.answer(empty_text)
        return

    markup = build_catalog_keyboard(folders)

    if isinstance(target, CallbackQuery):
        msg = target.message
        if header_image:
            if msg.photo:
                try:
                    await msg.edit_media(
                        media=InputMediaPhoto(media=header_image, caption=header_text),
                        reply_markup=markup
                    )
                    await target.answer()
                    return
                except Exception as e:
                    logger.warning(f"Could not edit catalog media: {e}")
            try:
                await msg.delete()
            except Exception:
                pass
            try:
                await target.bot.send_photo(
                    chat_id=msg.chat.id,
                    photo=header_image,
                    caption=header_text,
                    reply_markup=markup
                )
                await target.answer()
                return
            except Exception as e:
                logger.warning(f"Could not send catalog header photo: {e}")

        if msg.photo:
            try:
                await msg.delete()
            except Exception:
                pass
            await target.bot.send_message(chat_id=msg.chat.id, text=header_text, reply_markup=markup)
        else:
            try:
                await msg.edit_text(text=header_text, reply_markup=markup)
            except Exception:
                await target.bot.send_message(chat_id=msg.chat.id, text=header_text, reply_markup=markup)
        await target.answer()
    else:
        if header_image:
            try:
                await target.answer_photo(photo=header_image, caption=header_text, reply_markup=markup)
                return
            except Exception as e:
                logger.warning(f"Could not send catalog header photo: {e}")
        await target.answer(text=header_text, reply_markup=markup)


@router.message(CommandStart())
async def cmd_start(message: Message):
    """Handle /start command from any user."""
    from_user = message.from_user
    if from_user:
        await UserRepository.get_or_create(
            user_id=from_user.id,
            username=from_user.username,
            full_name=from_user.full_name
        )
    # Attach persistent bottom reply keyboard (Product List | My Orders)
    await message.answer(
        "👋 <b>Welcome!</b> Use the menu below anytime.",
        reply_markup=build_main_reply_keyboard()
    )
    await render_catalog_view(target=message, user_id=from_user.id)


@router.message(Command("products"))
@router.message(F.text.in_({"Product List", "Product Details"}))
async def msg_product_list(message: Message):
    """Handle persistent 'Product List' / 'Product Details' reply keyboard button or /products."""
    if message.from_user:
        await UserRepository.get_or_create(
            user_id=message.from_user.id,
            username=message.from_user.username,
            full_name=message.from_user.full_name
        )
    await render_catalog_view(target=message, user_id=message.from_user.id)


@router.callback_query(F.data == "back_catalog")
async def cb_back_catalog(callback: CallbackQuery):
    """Navigate back to products catalog."""
    await render_catalog_view(target=callback, user_id=callback.from_user.id)


@router.callback_query(F.data.startswith("fld_view:"))
async def cb_folder_view(callback: CallbackQuery):
    """
    Render course / folder details page matching Screenshot 2:
    Content details, demo link, quotes, support info, and pricing tiers.
    """
    folder_id = callback.data.split(":", 1)[1]
    folder = await FolderRepository.get_folder(folder_id)

    if not folder:
        await callback.answer("Course not found or has been removed.", show_alert=True)
        return

    demo_url = folder.get("demo_url")
    demo_section = f"\n<b>Demo :</b> <a href=\"{demo_url}\">Click me</a>\n" if demo_url else ""

    text = (
        f"<b>Content Details :-</b>\n"
        f"<blockquote>{folder.get('description', 'No details provided.')}</blockquote>"
        f"{demo_section}"
    )

    has_used_demo = await UserRepository.has_used_demo(callback.from_user.id, folder_id=folder_id)
    markup = build_folder_details_keyboard(folder, has_used_demo=has_used_demo)
    banner_file_id = folder.get("banner_file_id")

    msg = callback.message
    bot = callback.bot

    if banner_file_id:
        if msg.photo:
            try:
                await msg.edit_media(
                    media=InputMediaPhoto(media=banner_file_id, caption=text),
                    reply_markup=markup
                )
                await callback.answer()
                return
            except Exception:
                pass
        try:
            await msg.delete()
        except Exception:
            pass
        try:
            await bot.send_photo(
                chat_id=msg.chat.id,
                photo=banner_file_id,
                caption=text,
                reply_markup=markup
            )
            await callback.answer()
            return
        except Exception as e:
            logger.warning(f"Could not send photo banner: {e}")

    # Fallback to text message
    if msg.photo:
        try:
            await msg.delete()
        except Exception:
            pass
        await bot.send_message(chat_id=msg.chat.id, text=text, reply_markup=markup)
    else:
        try:
            await msg.edit_text(text=text, reply_markup=markup)
        except Exception:
            await bot.send_message(chat_id=msg.chat.id, text=text, reply_markup=markup)

    await callback.answer()


async def render_my_orders(target: Message | CallbackQuery, user_id: int):
    """Shared helper to display user's orders / subscriptions in clean format."""
    subs = await SubscriptionRepository.list_by_user(user_id)
    back_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Back to Menu", callback_data="back_catalog")]
    ])

    if not subs:
        empty_text = "📦 <b>My Orders</b>\n\nYou don't have any orders or subscriptions yet."
        if isinstance(target, CallbackQuery):
            await target.answer("You don't have any orders yet.", show_alert=True)
        else:
            await target.reply(empty_text, reply_markup=back_kb)
        return

    lines = ["📦 <b>My Orders</b>\n"]
    # Group combo sub-entries by base pay_ref if present so combo orders show cleanly once
    seen_orders = set()
    order_idx = 0
    for s in subs:
        pay_ref = s.get("pay_ref", "")
        combo_title = s.get("combo_title")
        if combo_title and pay_ref:
            base_ref = pay_ref.rsplit("_", 1)[0]
            if base_ref in seen_orders:
                continue
            seen_orders.add(base_ref)
            display_title = combo_title
        else:
            display_title = s.get("folder_title", "Plan")

        order_idx += 1
        amount = s.get("amount", 0)
        currency = s.get("currency", "INR")
        price_str = f"₹{int(amount) if float(amount).is_integer() else amount}" if currency == "INR" else f"{amount} {currency}"
        created_dt = s.get("created_at")
        date_str = created_dt.strftime("%d-%m-%Y") if created_dt else "N/A"
        status_raw = s.get("status", "active")
        status_str = "DELIVERED (Active)" if status_raw == "active" else "EXPIRED"

        lines.append(
            f"{order_idx}. 🎉 <b>{display_title}</b>\n"
            f"  Plan: {s.get('plan_label', 'Access')}\n"
            f"  Price: {price_str}\n"
            f"  Status: {status_str}\n"
            f"  Date: {date_str}\n"
        )
        if order_idx >= 15:
            break

    text = "\n".join(lines)
    if isinstance(target, CallbackQuery):
        await target.message.reply(text, reply_markup=back_kb)
        await target.answer()
    else:
        await target.reply(text, reply_markup=back_kb)


@router.message(Command("orders"))
@router.message(F.text == "My Orders")
async def msg_my_orders(message: Message):
    """Handle persistent 'My Orders' reply keyboard button or /orders."""
    await render_my_orders(target=message, user_id=message.from_user.id)


@router.callback_query(F.data == "my_subscriptions")
async def cb_my_subscriptions(callback: CallbackQuery):
    """Display user's active subscriptions and orders."""
    await render_my_orders(target=callback, user_id=callback.from_user.id)


@router.message(Command("privacy"))
async def cmd_privacy(message: Message):
    """Display privacy statement."""
    await message.answer(
        "🛡️ <b>Privacy Policy & Terms</b>\n\n"
        "1. All purchases provide non-transferable access for the specified duration.\n"
        "2. Private invite links are strictly linked to the purchasing account.\n"
        "3. Any attempt to share, forward, or leak invite links will result in automatic rejection.\n"
        "4. Automated systems will revoke access and remove accounts upon plan expiry.\n\n"
        "For inquiries, please contact our support team."
    )
