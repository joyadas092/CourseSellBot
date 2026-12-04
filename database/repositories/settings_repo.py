from typing import Optional, Dict, Any
from database.connection import DatabaseManager
from config import settings


class SettingsRepository:
    """Repository for dynamic bot settings (header text, review links, etc.)."""

    @classmethod
    def _collection(cls):
        if DatabaseManager.db is None:
            raise RuntimeError("Database is not connected")
        return DatabaseManager.db.bot_settings

    @classmethod
    async def get_setting(cls, key: str, default: Any = None) -> Any:
        col = cls._collection()
        doc = await col.find_one({"key": key})
        if doc and "value" in doc:
            return doc["value"]
        return default

    @classmethod
    async def set_setting(cls, key: str, value: Any) -> bool:
        col = cls._collection()
        await col.update_one(
            {"key": key},
            {"$set": {"key": key, "value": value}},
            upsert=True
        )
        return True

    @classmethod
    async def get_catalog_header(cls) -> str:
        return await cls.get_setting("catalog_header", settings.CATALOG_HEADER)

    @classmethod
    async def set_catalog_header(cls, text: str) -> bool:
        return await cls.set_setting("catalog_header", text)

    @classmethod
    async def get_catalog_header_image(cls) -> Optional[str]:
        return await cls.get_setting("catalog_header_image", None)

    @classmethod
    async def set_catalog_header_image(cls, file_id: Optional[str]) -> bool:
        return await cls.set_setting("catalog_header_image", file_id)

    @classmethod
    async def get_support_username(cls) -> str:
        return await cls.get_setting("support_username", settings.SUPPORT_USERNAME)

    @classmethod
    async def get_join_promo_settings(cls) -> Dict[str, Any]:
        """Fetch settings for Join Request Welcome Promotion on external groups/channels."""
        default_text = (
            "👋 <b>Welcome {name}!</b>\n\n"
            "Thank you for requesting to join <b>{channel}</b>.\n\n"
            "🔥 <b>Looking for Exclusive VIP Content & Premium Courses?</b>\n"
            "We offer top-rated premium access, courses, and VIP channels with instant automated activation!\n\n"
            "✨ <b>Why Join Us?</b>\n"
            "• ⚡ Instant automated single-use link delivery\n"
            "• 🎁 Free 2-Minute Demo preview available\n"
            "• 💳 Multiple easy payment options (UPI, PayPal, Crypto, Stars)\n"
            "• 🛡️ 100% Private, Safe & Verified\n\n"
            "👇 <b>Explore our catalog below to see everything we offer:</b>"
        )
        return {
            "enabled": await cls.get_setting("join_promo_enabled", True),
            "delay_seconds": int(await cls.get_setting("join_promo_delay_seconds", 0)),
            "text": await cls.get_setting("join_promo_text", default_text),
            "banner_file_id": await cls.get_setting("join_promo_banner", None)
        }

    @classmethod
    async def set_join_promo_setting(cls, field: str, value: Any) -> bool:
        """Update a specific join promo setting."""
        key_map = {
            "enabled": "join_promo_enabled",
            "delay_seconds": "join_promo_delay_seconds",
            "text": "join_promo_text",
            "banner": "join_promo_banner"
        }
        db_key = key_map.get(field, f"join_promo_{field}")
        return await cls.set_setting(db_key, value)

    @classmethod
    async def get_payment_methods_status(cls) -> Dict[str, bool]:
        """Return enabled/disabled status for the 4 payment methods."""
        return {
            "upiqr": bool(await cls.get_setting("pay_enabled_upiqr", True)),
            "stars": bool(await cls.get_setting("pay_enabled_stars", True)),
            "paypal": bool(await cls.get_setting("pay_enabled_paypal", True)),
            "crypto": bool(await cls.get_setting("pay_enabled_crypto", True)),
        }

    @classmethod
    async def is_payment_method_enabled(cls, method_key: str) -> bool:
        return bool(await cls.get_setting(f"pay_enabled_{method_key}", True))

    @classmethod
    async def toggle_payment_method(cls, method_key: str) -> bool:
        current = await cls.is_payment_method_enabled(method_key)
        new_val = not current
        await cls.set_setting(f"pay_enabled_{method_key}", new_val)
        return new_val
