"""Owner-managed admin roster and limited ticket authority."""

from __future__ import annotations

import pytest

from app.security.access import PermissionDenied
from app.security.admins import AdminService
from app.security.audit import AuditService
from app.tickets.model import TicketKind, TicketStatus


async def test_owner_adds_and_removes_admin(settings, database) -> None:
    service = AdminService(database, settings, AuditService(database))

    user = await service.add(settings.owner_id, 555001)

    assert user.is_admin is True
    assert user.captcha_ok is True
    assert 555001 in settings.readonly_admin_ids
    assert settings.is_admin(555001)
    assert [item.id for item in await service.list_admins()] == [555001]

    await service.remove(settings.owner_id, 555001)

    assert 555001 not in settings.readonly_admin_ids
    assert settings.is_admin(555001) is False


async def test_non_owner_cannot_manage_admins(settings, database) -> None:
    service = AdminService(database, settings, AuditService(database))

    with pytest.raises(PermissionDenied):
        await service.add(555002, 555003)

    await service.add(settings.owner_id, 555004)
    with pytest.raises(PermissionDenied):
        await service.remove(555003, 555004)


async def test_owner_cannot_be_removed(settings, database) -> None:
    service = AdminService(database, settings, AuditService(database))

    with pytest.raises(PermissionDenied):
        await service.remove(settings.owner_id, settings.owner_id)


async def test_admin_can_decide_application_but_not_donation(settings, database, tickets) -> None:
    service = AdminService(database, settings, AuditService(database))
    await service.add(settings.owner_id, 555005)

    application = await tickets.create(kind=TicketKind.WHITELIST, user_id=1, subject="whitelist")
    decided = await tickets.decide(
        application.id,
        status=TicketStatus.APPROVED,
        decided_by=555005,
    )
    assert decided.status == TicketStatus.APPROVED.value

    donation = await tickets.create(kind=TicketKind.DONATION, user_id=1, subject="donation")
    with pytest.raises(PermissionDenied):
        await tickets.decide(
            donation.id,
            status=TicketStatus.APPROVED,
            decided_by=555005,
        )
