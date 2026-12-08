import asyncio
import html
import logging
import random
import time
from typing import Optional, Tuple
from aiogram import Router, F, Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton

from config import settings
from database.repositories.folder_repo import FolderRepository
from database.repositories.subscription_repo import SubscriptionRepository

logger = logging.getLogger(__name__)

router = Router(name="random_files_router")

RANDOM_POST_DELETE_SECONDS = 20 * 60  # 20 minutes
MAX_ID_CACHE_TTL_SECONDS = 5 * 60     # Cache max_msg_id in memory for 5 minutes

# In-memory cache: {chat_id: (max_msg_id, cached_at_timestamp)}
_MAX_MSG_ID_CACHE: dict[int, Tuple[int, float]] = {}


def _extract_thumbnail_file_id(msg: Message) -> Optional[str]:
    """Extract thumbnail file_id (if any) from a Telegram message."""
    if msg.photo:
        return msg.photo[-1].file_id
    if msg.video and msg.video.thumbnail:
        return msg.video.thumbnail.file_id
    if msg.document and msg.document.thumbnail:
        return msg.document.thumbnail.file_id
    if msg.animation and msg.animation.thumbnail:
        return msg.animation.thumbnail.file_id
    if msg.audio and msg.audio.thumbnail:
        return msg.audio.thumbnail.file_id
    if msg.video_note and msg.video_note.thumbnail:
        return msg.video_note.thumbnail.file_id
    return None


def _build_private_post_link(chat_id: int, message_id: int) -> str:
    """
    Build t.me/c/<internal_id>/<msg_id> link for private supergroups/channels.
    Works for both regular groups and Forum Topic groups (Telegram opens the exact topic).
    """
    cid_str = str(abs(int(chat_id)))
    if str(chat_id).startswith("-100") and len(cid_str) > 3:
        internal_id = cid_str[3:]
    else:
        internal_id = cid_str
    return f"https://t.me/c/{internal_id}/{message_id}"


async def _probe_message_via_staging(
    bot: Bot,
    source_chat_id: int,
    message_id: int,
    staging_chat_id: int,
    keep_media_info: bool = False
) -> dict:
    """
    Probe a message_id in source_chat_id using the staging channel (-1004457875009).
    Immediately deletes any forwarded message from the staging channel.

    Returns:
        {
            "exists": bool,
            "protected": bool,
            "thumb_id": Optional[str],
            "caption": Optional[str]
        }
    """
    try:
        fwd = await bot.forward_message(
            chat_id=staging_chat_id,
            from_chat_id=source_chat_id,
            message_id=message_id,
            disable_notification=True
        )
        thumb_id = _extract_thumbnail_file_id(fwd) if keep_media_info else None
        caption = (fwd.caption or fwd.text or "")[:180] if keep_media_info else None
        try:
            await bot.delete_message(chat_id=staging_chat_id, message_id=fwd.message_id)
        except Exception:
            pass
        return {"exists": True, "protected": False, "thumb_id": thumb_id, "caption": caption}

    except TelegramRetryAfter as e:
        await asyncio.sleep(min(e.retry_after + 0.5, 5))
        return {"exists": False, "protected": False, "thumb_id": None, "caption": None}

    except TelegramBadRequest as e:
        err = str(e).lower()
        # Protected chat: Telegram refuses forwarding, which proves the message EXISTS!
        if "protected" in err or "can't be forwarded" in err or "has protected content" in err:
            return {"exists": True, "protected": True, "thumb_id": None, "caption": None}
        # Message does not exist / deleted
        return {"exists": False, "protected": False, "thumb_id": None, "caption": None}

    except TelegramForbiddenError:
        return {"exists": False, "protected": False, "thumb_id": None, "caption": None}
    except Exception as e:
        logger.debug(f"Probe error for {source_chat_id}:{message_id}: {e}")
        return {"exists": False, "protected": False, "thumb_id": None, "caption": None}


async def _probe_any_near(bot: Bot, source_chat_id: int, mid: int, staging_chat_id: int) -> bool:
    """Check mid and a couple adjacent IDs so a single deleted message doesn't break binary search."""
    for offset in (0, 1, 2):
        candidate = mid + offset
        if candidate < 1:
            continue
        res = await _probe_message_via_staging(bot, source_chat_id, candidate, staging_chat_id)
        if res["exists"]:
            return True
    return False


async def _find_max_message_id(bot: Bot, source_chat_id: int, staging_chat_id: int) -> int:
    """
    Find the approximate/exact latest message_id in source_chat_id using exponential + binary search.
    Uses 5-minute in-memory cache to avoid repeated probing.
    """
    now = time.time()
    cached = _MAX_MSG_ID_CACHE.get(source_chat_id)
    if cached and (now - cached[1]) < MAX_ID_CACHE_TTL_SECONDS:
        return cached[0]

    # Step 1: Exponential search to find upper bound
    low = 0
    step = 10
    while step <= 500_000:
        if await _probe_any_near(bot, source_chat_id, step, staging_chat_id):
            low = step
            step *= 2
        else:
            break

    if low == 0:
        # Check very small groups (IDs 1..9)
        for small_id in (5, 3, 2, 1):
            res = await _probe_message_via_staging(bot, source_chat_id, small_id, staging_chat_id)
            if res["exists"]:
                low = small_id
                break
        if low == 0:
            return 0

    high = step
    # Step 2: Binary search between low and high
    while low + 1 < high:
        mid = (low + high) // 2
        if await _probe_any_near(bot, source_chat_id, mid, staging_chat_id):
            low = mid
        else:
            high = mid

    _MAX_MSG_ID_CACHE[source_chat_id] = (low, now)
    return low


async def _auto_delete_random_post(bot: Bot, chat_id: int, message_id: int, delay_seconds: int = RANDOM_POST_DELETE_SECONDS):
    """Wait 20 minutes, delete the random file post, and send a deleted notice."""
    try:
        await asyncio.sleep(delay_seconds)
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception as e:
            logger.debug(f"Could not delete random file message {message_id} in {chat_id}: {e}")
        await bot.send_message(
            chat_id=chat_id,
            text=(
                "🗑️ <b>Random file message deleted</b> (20-minute timer expired).\n"
                "Tap <b>Send random Files</b> or send /random anytime for a new one!"
            ),
            protect_content=True
        )
    except asyncio.CancelledError:
        pass
    except Exception as e:
        logger.warning(f"Error in random post auto-delete task: {e}")


# ==========================================
# User: Send Random Files / /random
# ==========================================

async def _handle_send_random_file(message: Message):
    user = message.from_user
    if not user:
        return

    active_subs = await SubscriptionRepository.get_user_active_subscriptions(user.id)
    if not active_subs:
        await message.reply(
            "❌ <b>You don't have subscribed anything!</b>\n\n"
            "Please subscribe to a course or combo plan from <b>Product List</b> first.",
            protect_content=True
        )
        return

    # Map valid chat_id -> group/course name (prefer latest target_chat_id from FolderRepository)
    folders = await FolderRepository.get_all_folders(only_active=False)
    folder_chat_map = {
        f["folder_id"]: int(f["target_chat_id"])
        for f in folders
        if f.get("folder_id") and f.get("target_chat_id")
    }

    chat_names: dict[int, str] = {}
    for sub in active_subs:
        fid = sub.get("folder_id")
        cid = folder_chat_map.get(fid) or sub.get("target_chat_id")
        if cid and int(cid) not in (0, -1000000000000):
            cid_int = int(cid)
            if cid_int > 0:
                cid_int = int(f"-100{cid_int}")
            chat_names[cid_int] = sub.get("folder_title") or "Course Group"

    if not chat_names:
        await message.reply(
            "❌ <b>You don't have subscribed anything!</b>\n\n"
            "Please subscribe to a valid course first.",
            protect_content=True
        )
        return

    staging_id = getattr(settings, "STAGING_CHANNEL_ID", -1004457875009)
    chosen_cid = random.choice(list(chat_names.keys()))
    group_name = chat_names[chosen_cid]

    status_msg = await message.reply("🎲 <i>Picking a random file from your subscribed group...</i>", protect_content=True)

    max_id = await _find_max_message_id(message.bot, chosen_cid, staging_id)
    if max_id < 1:
        try:
            await status_msg.edit_text(
                f"⚠️ Could not find any posts in <b>{html.escape(group_name)}</b> right now.\n"
                "Make sure the bot is Admin in both the course group and staging channel."
            )
        except Exception:
            pass
        return

    # Try up to 8 random message IDs to land on a valid (non-deleted) post
    picked_msg_id = None
    picked_thumb = None
    picked_caption = None

    for _ in range(8):
        candidate_id = random.randint(1, max_id)
        probe = await _probe_message_via_staging(
            message.bot,
            source_chat_id=chosen_cid,
            message_id=candidate_id,
            staging_chat_id=staging_id,
            keep_media_info=True
        )
        if probe["exists"]:
            picked_msg_id = candidate_id
            picked_thumb = probe["thumb_id"]
            picked_caption = probe["caption"]
            break

    if not picked_msg_id:
        picked_msg_id = random.randint(1, max_id)

    post_link = _build_private_post_link(chosen_cid, picked_msg_id)
    info_line = f"📝 <b>Caption:</b> {html.escape(picked_caption)}\n" if picked_caption else ""

    text = (
        "Here is our file ⛔:\n"
        f"{post_link}\n\n"
        f"📁 <b>From Group:</b> {html.escape(group_name)}\n"
        f"{info_line}"
        "\nWatch and enjoy! 🍿\n\n"
        "⏳ <i>This message will be deleted automatically in 20 minutes.</i>"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔗 Open Post in Group", url=post_link)]
    ])

    try:
        await status_msg.delete()
    except Exception:
        pass

    sent_msg = None
    if picked_thumb:
        try:
            sent_msg = await message.answer_photo(
                photo=picked_thumb,
                caption=text,
                reply_markup=kb,
                protect_content=True
            )
        except Exception as e:
            logger.warning(f"Failed to send thumbnail for random post: {e}")

    if not sent_msg:
        sent_msg = await message.answer(
            text=text,
            reply_markup=kb,
            protect_content=True,
            disable_web_page_preview=True
        )

    asyncio.create_task(
        _auto_delete_random_post(
            bot=message.bot,
            chat_id=sent_msg.chat.id,
            message_id=sent_msg.message_id,
            delay_seconds=RANDOM_POST_DELETE_SECONDS
        )
    )


@router.message(Command("random"))
async def cmd_random_file(message: Message):
    """Handle /random command."""
    await _handle_send_random_file(message)


@router.message(F.text == "Send random Files")
async def btn_send_random_files(message: Message):
    """Handle persistent 'Send random Files' reply keyboard button."""
    await _handle_send_random_file(message)
