from datetime import datetime, timezone
from typing import Optional, Dict, Any, List
from database.connection import DatabaseManager


class UserRepository:
    """Repository for managing Telegram users and overall stats."""

    @classmethod
    def _collection(cls):
        if DatabaseManager.db is None:
            raise RuntimeError("Database is not connected")
        return DatabaseManager.db.users

    @classmethod
    async def get_or_create(cls, user_id: int, username: Optional[str] = None, full_name: Optional[str] = None) -> Dict[str, Any]:
        """Get or create user record."""
        col = cls._collection()
        user = await col.find_one({"user_id": int(user_id)})
        now = datetime.now(timezone.utc)
        if not user:
            user = {
                "user_id": int(user_id),
                "username": username,
                "full_name": full_name,
                "created_at": now,
                "last_active": now,
                "total_orders": 0,
                "total_spent_inr": 0.0
            }
            await col.insert_one(user)
        else:
            await col.update_one(
                {"user_id": int(user_id)},
                {"$set": {
                    "last_active": now,
                    "username": username,
                    "full_name": full_name
                }}
            )
        return user

    @classmethod
    async def get_user_count(cls) -> int:
        """Total user count."""
        col = cls._collection()
        return await col.count_documents({})

    @classmethod
    async def get_all_user_ids(cls) -> List[int]:
        """Get list of all user IDs for broadcast."""
        col = cls._collection()
        cursor = col.find({}, {"user_id": 1})
        docs = await cursor.to_list(length=100000)
        return [d["user_id"] for d in docs if "user_id" in d]

    @classmethod
    async def get_demo_user_ids(cls) -> List[int]:
        """Get list of users who claimed the free demo trial."""
        col = cls._collection()
        cursor = col.find({"has_used_demo": True}, {"user_id": 1})
        docs = await cursor.to_list(length=100000)
        return [d["user_id"] for d in docs if "user_id" in d]

    @classmethod
    async def get_total_demo_claimed_count(cls) -> int:
        """Count total users who have claimed the free demo."""
        col = cls._collection()
        return await col.count_documents({"has_used_demo": True})

    @classmethod
    async def record_purchase(cls, user_id: int, amount_inr: float):
        """Update purchase stats for a user."""
        col = cls._collection()
        await col.update_one(
            {"user_id": int(user_id)},
            {
                "$inc": {
                    "total_orders": 1,
                    "total_spent_inr": float(amount_inr)
                }
            }
        )

    @classmethod
    async def has_used_demo(cls, user_id: int, folder_id: Optional[str] = None) -> bool:
        """Check if user has already consumed free demo for a specific folder/course."""
        col = cls._collection()
        user = await col.find_one({"user_id": int(user_id)})
        if not user:
            return False
        if folder_id:
            used_folders = user.get("used_demo_folders", [])
            # Also check legacy single demo_folder_id for backward compatibility
            if folder_id in used_folders or user.get("demo_folder_id") == folder_id:
                return True
            return False
        return bool(user.get("has_used_demo", False))

    @classmethod
    async def mark_demo_used(cls, user_id: int, folder_id: str) -> bool:
        """Mark demo as consumed for this specific folder/course."""
        col = cls._collection()
        now = datetime.now(timezone.utc)
        result = await col.update_one(
            {"user_id": int(user_id)},
            {
                "$set": {
                    "has_used_demo": True,
                    "demo_used_at": now
                },
                "$addToSet": {
                    "used_demo_folders": folder_id
                }
            },
            upsert=True
        )
        return result.modified_count > 0 or result.upserted_id is not None

    @classmethod
    async def reset_demo(cls, user_id: int, folder_id: Optional[str] = None) -> bool:
        """Reset demo usage for a user. If folder_id provided, resets only for that course."""
        col = cls._collection()
        now = datetime.now(timezone.utc)
        if folder_id:
            result = await col.update_one(
                {"user_id": int(user_id)},
                {
                    "$pull": {"used_demo_folders": folder_id},
                    "$set": {"demo_reset_at": now}
                }
            )
        else:
            result = await col.update_one(
                {"user_id": int(user_id)},
                {
                    "$set": {
                        "has_used_demo": False,
                        "used_demo_folders": [],
                        "demo_reset_at": now
                    },
                    "$unset": {"demo_folder_id": ""}
                }
            )
        return result.modified_count > 0
