"""Dynamic admin roster stored in SQLite.

The owner can grant or revoke admin rights without redeploying. Admin ids are
mirrored into ``Settings.admin_ids`` so the existing synchronous permission
helpers (filters, keyboards, ticket decisions) keep working unchanged.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select

from app.config import Settings
from app.db.models import User
from app.db.session import Database
from app.security.access import PermissionDenied, require_owner
from app.security.audit import AuditService


class AdminService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        audit: AuditService | None = None,
    ) -> None:
        self.database = database
        self.settings = settings
        self.audit = audit or AuditService(database)
        # ADMINS from ENV are permanent; DB admins are managed dynamically.
        self._env_ids = set(settings.readonly_admin_ids)

    async def sync(self) -> set[int]:
        """Load DB admins and mirror them into settings for sync checks."""

        async with self.database.session() as session:
            ids = set((await session.scalars(select(User.id).where(User.is_admin.is_(True)))).all())
        ids.update(self._env_ids)
        ids.discard(self.settings.owner_id)
        self.settings.admin_ids = ",".join(str(item) for item in sorted(ids))
        return ids

    async def list_admins(self) -> list[User]:
        async with self.database.session() as session:
            result = await session.scalars(
                select(User)
                .where(User.is_admin.is_(True), User.id != self.settings.owner_id)
                .order_by(User.id)
            )
            return list(result.all())

    async def add(self, actor_id: int, target_id: int) -> User:
        require_owner(self.settings, actor_id, action="add_admin")
        if target_id == self.settings.owner_id:
            raise PermissionDenied("Owner is always an admin")
        if target_id <= 0:
            raise ValueError("invalid Telegram id")
        async with self.database.session() as session:
            user = await session.get(User, target_id)
            if user is None:
                user = User(
                    id=target_id,
                    username=None,
                    first_name=None,
                    is_admin=True,
                    captcha_ok=True,
                    last_seen_at=datetime.now(UTC),
                )
                session.add(user)
            else:
                user.is_admin = True
                user.captcha_ok = True
            await session.flush()
            await session.refresh(user)
            session.expunge(user)
        await self.audit.record(
            actor_id=actor_id,
            action="admin_add",
            target=str(target_id),
            result="ok",
        )
        await self.sync()
        return user

    async def remove(self, actor_id: int, target_id: int) -> None:
        require_owner(self.settings, actor_id, action="remove_admin")
        if target_id == self.settings.owner_id:
            raise PermissionDenied("Owner cannot be removed")
        async with self.database.session() as session:
            user = await session.get(User, target_id)
            if user is None:
                raise LookupError("Admin not found")
            user.is_admin = False
        await self.audit.record(
            actor_id=actor_id,
            action="admin_remove",
            target=str(target_id),
            result="ok",
        )
        await self.sync()
