import asyncio
import html
import logging
import random
import re
from typing import Optional
from aiogram import Router, F, Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton

from config import settings
from database.repositories.folder_repo import FolderRepository
from database.repositories.post_repo import PostRepository
from database.repositories.subscription_repo import SubscriptionRepository

logger = logging.getLogger(__name__)

router = Router(name="random_files_router")

RANDOM_POST_DELETE_SECONDS = 20 * 60  # 20 minutes


def _extract_thumbnail_file_id(msg: Message) -> tuple[Optional[str], str]:
    """Extract thumbnail file_id (if any) and media_type from a Telegram message."""
    if msg.photo:
        return msg.photo[-1].file_id, "photo"
    if msg.video:
        thumb = msg.video.thumbnail.file_id if msg.video.thumbnail else None
        return thumb, "video"
    if msg.document:
        thumb = msg.document.thumbnail.file_id if msg.document.thumbnail else None
        return thumb, "document"
    if msg.animation:
        thumb = msg.animation.thumbnail.file_id if msg.animation.thumbnail else None
        return thumb, "animation"
    if msg.audio:
        thumb = msg.audio.thumbnail.file_id if msg.audio.thumbnail else None
        return thumb, "audio"
    if msg.video_note:
        thumb = msg.video_note.thumbnail.file_id if msg.video_note.thumbnail else None
        return thumb, "video_note"
    return None, "text"


def _build_private_post_link(chat_id: int, message_id: int, topic_id: Optional[int] = None) -> str:
    """Build t.me/c/<id>/[topic_id/]<msg_id> link for private supergroups/channels."""
    cid_str = str(abs(int(chat_id)))
    if str(chat_id).startswith("-100") and len(cid_str) > 3:
        internal_id = cid_str[3:]
    else:
        internal_id = cid_str
    if topic_id:
        return f"https://t.me/c/{internal_id}/{int(topic_id)}/{message_id}"
    return f"https://t.me/c/{internal_id}/{message_id}"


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
# Live Group/Channel Post Indexer
# ==========================================

_LINK_PATTERN = re.compile(r"https?://t\.me/c/(\d+)/(\d+)(?:/(\d+))?")


async def _index_links_from_text(raw_text: str, thumb_id: Optional[str] = None, caption: Optional[str] = None) -> int:
    """Parse and index any t.me/c/<chat_id>/[topic_id/]<msg_id> links found in text."""
    if not raw_text:
        return 0
    matches = _LINK_PATTERN.findall(raw_text)
    count = 0
    for internal_cid, part2, part3 in matches:
        full_cid = int(f"-100{internal_cid}")
        if part3:
            topic_id = int(part2)
            msg_id = int(part3)
        else:
            topic_id = None
            msg_id = int(part2)
        await PostRepository.index_post(
            chat_id=full_cid,
            message_id=msg_id,
            thumb_file_id=thumb_id,
            caption=caption,
            topic_id=topic_id
        )
        count += 1
    return count


async def _index_staging_message(msg: Message, registered_chat_ids: set[int]) -> int:
    """
    Index a message from the staging channel (-1004457875009):
    1) Any t.me/c/... links inside text/caption
    2) Forwarded origin if forwarded from a registered course channel/group
    3) The staging message itself if staging channel is also a registered course
    """
    thumb_id, media_type = _extract_thumbnail_file_id(msg)
    caption = msg.caption or msg.text
    indexed = 0

    # 1. Links inside text/caption
    indexed += await _index_links_from_text(caption or "", thumb_id=thumb_id, caption=caption)

    # 2. Forwarded origin from a registered course channel
    origin = getattr(msg, "forward_origin", None)
    origin_chat = getattr(origin, "chat", None)
    origin_msg_id = getattr(origin, "message_id", None)
    if origin_chat and origin_msg_id and origin_chat.id in registered_chat_ids:
        await PostRepository.index_post(
            chat_id=origin_chat.id,
            message_id=origin_msg_id,
            thumb_file_id=thumb_id,
            caption=caption,
            media_type=media_type
        )
        indexed += 1

    # 3. Staging channel itself if registered as a course
    if msg.chat and msg.chat.id in registered_chat_ids and indexed == 0:
        await PostRepository.index_post(
            chat_id=msg.chat.id,
            message_id=msg.message_id,
            thumb_file_id=thumb_id,
            caption=caption,
            media_type=media_type,
            topic_id=getattr(msg, "message_thread_id", None)
        )
        indexed += 1

    return indexed


async def _try_index_course_message(msg: Message):
    """Index incoming posts from registered course groups/channels or the staging channel."""
    if not msg or not msg.chat:
        return

    chat_id = msg.chat.id
    topic_id = getattr(msg, "message_thread_id", None)
    staging_id = getattr(settings, "STAGING_CHANNEL_ID", -1004457875009)

    try:
        folders = await FolderRepository.get_all_folders(only_active=False)
        registered_chat_ids = {int(f["target_chat_id"]) for f in folders if f.get("target_chat_id")}

        if chat_id == staging_id:
            if any([msg.text, msg.caption, msg.photo, msg.video, msg.document, msg.animation, msg.audio, msg.voice, msg.video_note]):
                await _index_staging_message(msg, registered_chat_ids)
            return

        if chat_id not in registered_chat_ids:
            return

        # Capture forum topic creation/rename events so we always know the topic name
        if getattr(msg, "forum_topic_created", None) and topic_id:
            await PostRepository.save_topic_name(chat_id, topic_id, msg.forum_topic_created.name)
            return
        if getattr(msg, "forum_topic_edited", None) and topic_id and msg.forum_topic_edited.name:
            await PostRepository.save_topic_name(chat_id, topic_id, msg.forum_topic_edited.name)
            return

        # Skip other service messages without content
        if not any([msg.text, msg.caption, msg.photo, msg.video, msg.document, msg.animation, msg.audio, msg.voice, msg.video_note]):
            return

        topic_name = None
        if topic_id:
            reply = getattr(msg, "reply_to_message", None)
            if reply and getattr(reply, "forum_topic_created", None):
                topic_name = reply.forum_topic_created.name
                await PostRepository.save_topic_name(chat_id, topic_id, topic_name)
            else:
                topic_name = await PostRepository.get_topic_name(chat_id, topic_id)

        thumb_id, media_type = _extract_thumbnail_file_id(msg)
        caption = msg.caption or msg.text
        await PostRepository.index_post(
            chat_id=chat_id,
            message_id=msg.message_id,
            thumb_file_id=thumb_id,
            caption=caption,
            media_type=media_type,
            topic_id=topic_id,
            topic_name=topic_name
        )
    except Exception as e:
        logger.debug(f"Failed to index post {msg.message_id} in {chat_id}: {e}")


@router.channel_post()
async def on_channel_post_index(message: Message):
    await _try_index_course_message(message)


@router.message(F.chat.type.in_({"group", "supergroup"}))
async def on_group_message_index(message: Message):
    await _try_index_course_message(message)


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

    # Map chat_id -> group/course name
    chat_names: dict[int, str] = {}
    for sub in active_subs:
        cid = sub.get("target_chat_id")
        if cid and int(cid) != -1000000000000:
            chat_names[int(cid)] = sub.get("folder_title") or "Course Group"

    if not chat_names:
        await message.reply(
            "❌ <b>You don't have subscribed anything!</b>\n\n"
            "Please subscribe to a valid course first.",
            protect_content=True
        )
        return

    chat_ids = list(chat_names.keys())
    post = await PostRepository.get_random_post_for_chats(chat_ids)

    # Fallback: check if any subscribed folder has post_min_id / post_max_id configured
    if not post:
        folders = await FolderRepository.get_all_folders(only_active=False)
        ranged = [
            f for f in folders
            if int(f.get("target_chat_id", 0)) in chat_names and int(f.get("post_max_id", 0)) > 0
        ]
        if ranged:
            chosen_folder = random.choice(ranged)
            cid = int(chosen_folder["target_chat_id"])
            min_id = max(1, int(chosen_folder.get("post_min_id", 1)))
            max_id = max(min_id, int(chosen_folder.get("post_max_id", 1)))
            post = {
                "chat_id": cid,
                "message_id": random.randint(min_id, max_id),
                "thumb_file_id": None,
                "caption": None,
            }

    if not post:
        await message.reply(
            "⏳ <b>No files indexed yet for your subscribed group(s)!</b>\n\n"
            "As soon as new files/posts are uploaded in your subscribed group(s), they will appear here randomly.",
            protect_content=True
        )
        return

    target_cid = int(post["chat_id"])
    target_msg_id = int(post["message_id"])
    topic_id = post.get("topic_id")
    topic_name = post.get("topic_name")
    if topic_id and not topic_name:
        topic_name = await PostRepository.get_topic_name(target_cid, topic_id)

    group_name = chat_names.get(target_cid, "Subscribed Group")
    post_link = _build_private_post_link(target_cid, target_msg_id, topic_id=topic_id)
    thumb_id = post.get("thumb_file_id")
    caption_snippet = (post.get("caption") or "").strip()

    topic_line = f"📂 <b>Topic:</b> {html.escape(topic_name)}\n" if topic_name else ""
    info_line = f"📝 <b>Caption:</b> {html.escape(caption_snippet[:150])}\n" if caption_snippet else ""
    text = (
        "🎲 <b>Random File From Your Subscription</b>\n\n"
        f"📁 <b>From Group:</b> {html.escape(group_name)}\n"
        f"{topic_line}"
        f"{info_line}"
        f"🔗 <a href=\"{post_link}\">Open Post Directly in Group</a>\n\n"
        "🔒 <i>Protected message — forwarding is disabled.</i>\n"
        "⏳ <i>This message will be deleted automatically in 20 minutes.</i>"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔗 Open Post in Group", url=post_link)]
    ])

    sent_msg = None
    if thumb_id:
        try:
            sent_msg = await message.answer_photo(
                photo=thumb_id,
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


# ==========================================
# Admin Helper: Set Post ID Range for Old Posts
# ==========================================

@router.message(Command("setpostrange"))
async def cmd_set_post_range(message: Message):
    """Admin command: /setpostrange <folder_id> <min_id> <max_id>"""
    if not message.from_user or message.from_user.id not in settings.ADMIN_IDS:
        await message.reply("⛔ Unauthorized.")
        return

    parts = (message.text or "").strip().split()
    if len(parts) != 4 or not parts[2].isdigit() or not parts[3].isdigit():
        await message.reply(
            "ℹ️ <b>Usage:</b> <code>/setpostrange &lt;folder_id&gt; &lt;min_id&gt; &lt;max_id&gt;</code>\n"
            "Example: <code>/setpostrange fld_abc123 10 2500</code>\n"
            "<i>Use this to allow random post links from existing old posts in a group.</i>"
        )
        return

    folder_id = parts[1].strip()
    min_id = int(parts[2])
    max_id = int(parts[3])
    if max_id < min_id or min_id < 1:
        await message.reply("❌ Invalid range. Ensure <code>1 &lt;= min_id &lt;= max_id</code>.")
        return

    folder = await FolderRepository.get_folder(folder_id)
    if not folder:
        await message.reply(f"❌ Folder <code>{html.escape(folder_id)}</code> not found.")
        return

    await FolderRepository.update_folder(folder_id, {
        "post_min_id": min_id,
        "post_max_id": max_id
    })
    await message.reply(
        f"✅ Post ID range updated for <b>{html.escape(folder['title'])}</b>: "
        f"<code>{min_id}</code> – <code>{max_id}</code>!"
    )


@router.message(Command("indexlinks"))
async def cmd_index_links(message: Message):
    """
    Admin command to bulk-index t.me/c/<chat_id>/[topic_id/]<msg_id> links directly.
    Usage: /indexlinks followed by one or more links on new lines.
    """
    if not message.from_user or message.from_user.id not in settings.ADMIN_IDS:
        await message.reply("⛔ Unauthorized.")
        return

    count = await _index_links_from_text(message.text or "")
    if count == 0:
        await message.reply(
            "ℹ️ <b>Usage:</b> Send <code>/indexlinks</code> along with one or more Telegram post links:\n\n"
            "<code>/indexlinks\nhttps://t.me/c/1234567890/45/123\nhttps://t.me/c/1234567890/456</code>"
        )
        return

    await message.reply(f"✅ Indexed <b>{count}</b> post link(s) for <b>Send random Files</b>!")


@router.message(Command("scanstaging"))
async def cmd_scan_staging(message: Message):
    """
    Admin command to scan existing messages in the Staging Channel (-1004457875009)
    or any non-protected channel:
    Usage: /scanstaging <start_id> <end_id> [chat_id]
    """
    if not message.from_user or message.from_user.id not in settings.ADMIN_IDS:
        await message.reply("⛔ Unauthorized.")
        return

    parts = (message.text or "").strip().split()
    if len(parts) < 3 or not parts[1].isdigit() or not parts[2].isdigit():
        staging_id = getattr(settings, "STAGING_CHANNEL_ID", -1004457875009)
        await message.reply(
            "ℹ️ <b>Usage:</b> <code>/scanstaging &lt;start_id&gt; &lt;end_id&gt; [chat_id]</code>\n"
            f"Default channel: <code>{staging_id}</code>\n"
            "Example: <code>/scanstaging 1 500</code>"
        )
        return

    start_id = int(parts[1])
    end_id = int(parts[2])
    target_chat_id = int(parts[3]) if len(parts) > 3 else getattr(settings, "STAGING_CHANNEL_ID", -1004457875009)

    if end_id < start_id or start_id < 1:
        await message.reply("❌ Invalid range. Ensure <code>1 &lt;= start_id &lt;= end_id</code>.")
        return
    if (end_id - start_id) > 2000:
        await message.reply("⚠️ Please scan at most <b>2000</b> messages per command (e.g. <code>/scanstaging 1 2000</code>, then <code>2001 4000</code>).")
        return

    folders = await FolderRepository.get_all_folders(only_active=False)
    registered_chat_ids = {int(f["target_chat_id"]) for f in folders if f.get("target_chat_id")}

    total = end_id - start_id + 1
    status_msg = await message.reply(
        f"⏳ <b>Scanning channel</b> <code>{target_chat_id}</code>\n"
        f"Range: <code>{start_id}</code> – <code>{end_id}</code> ({total} IDs)..."
    )

    scanned = 0
    indexed_posts = 0

    for mid in range(start_id, end_id + 1):
        scanned += 1
        try:
            fwd = await message.bot.forward_message(
                chat_id=message.chat.id,
                from_chat_id=target_chat_id,
                message_id=mid,
                disable_notification=True
            )
            # Extract links / forward_origin / media from forwarded message
            added = await _index_staging_message(fwd, registered_chat_ids)
            if added == 0 and any([fwd.text, fwd.caption, fwd.photo, fwd.video, fwd.document, fwd.animation, fwd.audio]):
                thumb_id, media_type = _extract_thumbnail_file_id(fwd)
                await PostRepository.index_post(
                    chat_id=target_chat_id,
                    message_id=mid,
                    thumb_file_id=thumb_id,
                    caption=fwd.caption or fwd.text,
                    media_type=media_type
                )
                added = 1
            indexed_posts += added

            try:
                await message.bot.delete_message(chat_id=message.chat.id, message_id=fwd.message_id)
            except Exception:
                pass

        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except (TelegramBadRequest, TelegramForbiddenError):
            pass
        except Exception as e:
            logger.debug(f"Scan error at msg {mid}: {e}")

        if scanned % 25 == 0 or scanned == total:
            try:
                await status_msg.edit_text(
                    f"⏳ <b>Scanning</b> <code>{target_chat_id}</code>...\n"
                    f"Progress: <b>{scanned}/{total}</b> | Indexed: <b>{indexed_posts}</b>"
                )
            except Exception:
                pass
        await asyncio.sleep(0.12)

    await status_msg.edit_text(
        f"✅ <b>Staging Scan Complete!</b>\n\n"
        f"📢 <b>Channel:</b> <code>{target_chat_id}</code>\n"
        f"🔍 <b>Checked IDs:</b> {start_id} – {end_id} ({total})\n"
        f"📦 <b>Posts Indexed:</b> <b>{indexed_posts}</b>"
    )
