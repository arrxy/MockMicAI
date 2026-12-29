from uuid import UUID

from src.db.connection import SessionLocal
from src.service.user.models import User


async def get_user_by_id(user_id: UUID) -> User | None:
    async with SessionLocal() as session:
        return await session.get(User, user_id)
