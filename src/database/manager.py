"""
Database Manager for PoE2 Build Optimizer
Handles database initialization, queries, and management
"""

import logging
import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .models import Base, Item, ItemMod, PassiveNode, SavedBuild, SkillGem

try:
    from ..config import settings
except ImportError:
    from src.config import settings

logger = logging.getLogger(__name__)


class SaveBuildInput(BaseModel):
    """Input validation for saving builds"""

    name: str = Field(..., min_length=1, max_length=100)
    user_id: Optional[str] = Field(None, max_length=50)
    character_data: Dict[str, Any]

    @field_validator("name", "user_id")
    @classmethod
    def sanitize_string(cls, v):
        """Sanitize string inputs"""
        if v is None:
            return v
        # Remove null bytes and control characters
        v = re.sub(r"[\x00-\x1f\x7f-\x9f]", "", v)
        return v.strip()


class DatabaseManager:
    """Manages database connections and operations"""

    def __init__(self, db_url: Optional[str] = None) -> None:
        self.db_url = db_url or settings.DATABASE_URL

        # Convert sqlite:/// to sqlite+aiosqlite:/// for async support
        if self.db_url.startswith("sqlite:///"):
            async_url = self.db_url.replace("sqlite:///", "sqlite+aiosqlite:///")
        else:
            async_url = self.db_url

        self.engine = create_async_engine(async_url, echo=settings.DB_ECHO, future=True)

        self.async_session = async_sessionmaker(
            self.engine, class_=AsyncSession, expire_on_commit=False
        )

    async def initialize(self):
        """Initialize database schema"""
        try:
            async with self.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            logger.info("Database initialized successfully")
        except Exception as e:
            logger.error(f"Database initialization failed: {e}")
            raise

    async def get_all_items(self) -> List[Dict[str, Any]]:
        """Get all items from database"""
        async with self.async_session() as session:
            result = await session.execute(select(Item))
            items = result.scalars().all()
            return [{"name": item.name, "type": item.item_class} for item in items]

    async def get_passive_tree(self) -> Dict[str, Any]:
        """Get complete passive tree data"""
        async with self.async_session() as session:
            result = await session.execute(select(PassiveNode))
            nodes = result.scalars().all()

            return {
                "nodes": [
                    {
                        "id": node.node_id,
                        "name": node.name,
                        "isKeystone": node.is_keystone,
                        "stats": node.stats,
                    }
                    for node in nodes
                ]
            }

    async def get_all_skills(self) -> List[Dict[str, Any]]:
        """Get all skill gems"""
        async with self.async_session() as session:
            result = await session.execute(select(SkillGem))
            skills = result.scalars().all()
            return [{"name": skill.name, "tags": skill.tags} for skill in skills]

    async def save_build(self, build_data: Dict[str, Any]) -> int:
        """
        Save a build to database with input validation.

        Args:
            build_data: Build data containing name, user_id, and character_data

        Returns:
            ID of the saved build

        Raises:
            ValueError: If input validation fails
        """
        # Validate and sanitize inputs using Pydantic
        try:
            build_input = SaveBuildInput(
                name=build_data.get("name", "Unnamed Build"),
                user_id=build_data.get("user_id"),
                character_data=build_data,
            )
        except Exception as e:
            logger.warning(f"Invalid build data: {e}")
            raise ValueError(f"Invalid build data: {e}")

        async with self.async_session() as session:
            build = SavedBuild(
                build_name=build_input.name,
                character_data=build_input.character_data,
                user_id=build_input.user_id,
            )
            session.add(build)
            await session.commit()
            return build.id

    async def test_connection(self) -> bool:
        """Test database connection"""
        try:
            async with self.engine.connect() as conn:
                await conn.execute(select(1))
            return True
        except Exception as e:
            logger.error(f"Database connection test failed: {e}")
            return False

    async def close(self):
        """Close database connections"""
        await self.engine.dispose()
