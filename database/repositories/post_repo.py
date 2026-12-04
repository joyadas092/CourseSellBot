from datetime import datetime, timezone
from typing import List, Optional, Dict, Any
from database.connection import DatabaseManager


class PostRepository:
    """Repository for indexing posts/files from course groups & channels for random file discovery."""

    @classmethod
    def _collection(cls):
        if DatabaseManager.db is None:
            raise RuntimeError("Database is not connected")
        return DatabaseManager.db.group_posts

    @classmethod
    async def index_post(
        cls,
        chat_id: int,
        message_id: int,
        thumb_file_id: Optional[str] = None,
        caption: Optional[str] = None,
        media_type: str = "post"
    ) -> bool:
        """Upsert an indexed post from a course group/channel."""
        col = cls._collection()
        await col.update_one(
            {"chat_id": int(chat_id), "message_id": int(message_id)},
            {
                "$set": {
                    "chat_id": int(chat_id),
                    "message_id": int(message_id),
                    "thumb_file_id": thumb_file_id,
                    "caption": (caption or "")[:200] if caption else None,
                    "media_type": media_type,
                    "indexed_at": datetime.now(timezone.utc)
                }
            },
            upsert=True
        )
        return True

    @classmethod
    async def get_random_post_for_chats(cls, chat_ids: List[int]) -> Optional[Dict[str, Any]]:
        """Pick 1 random indexed post across any of the given chat_ids using MongoDB $sample."""
        if not chat_ids:
            return None
        col = cls._collection()
        pipeline = [
            {"$match": {"chat_id": {"$in": [int(cid) for cid in chat_ids]}}},
            {"$sample": {"size": 1}}
        ]
        docs = await col.aggregate(pipeline).to_list(length=1)
        return docs[0] if docs else None

    @classmethod
    async def get_post_count_for_chat(cls, chat_id: int) -> int:
        col = cls._collection()
        return await col.count_documents({"chat_id": int(chat_id)})
