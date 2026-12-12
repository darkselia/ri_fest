from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from applications.models import Application
from festivals.models import Festival
from festivals.services import get_effective_status, synchronize_locked_festival

from .models import AuditEvent, PaymentOperation

MISSING_VERSION = object()
MAX_AMOUNT = Decimal("9999999999.99")


def payment_allowed(application):
    state = get_effective_status(application.festival)
    return (
        application.status in ("active", "withdrawn", "archived")
        and state in ("open", "running", "archived")
        and (application.status != "archived" or state == "archived")
        and application.owner_id is not None
        and application.owner.is_active
        and application.anonymized_at is None
    )


@dataclass(frozen=True)
class PaymentChange:
    application: Application
    previous_updated_at: datetime
    changed: bool
    replayed: bool = False


def change_paid_amount(
    *,
    festival_id,
    application_id,
    actor,
    action,
    amount,
    operation_id,
    expected_audit_id=MISSING_VERSION,
):
    """Serialize money changes with application edits and festival transitions."""
    if action not in AuditEvent.Action.values:
        raise ValidationError("Выберите действие с оплатой.")
    try:
        operation_id = UUID(str(operation_id))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError("Не удалось подтвердить операцию оплаты.") from None
    try:
        if isinstance(amount, (float, bool)):
            raise InvalidOperation
        amount = Decimal(amount)
        if (
            not amount.is_finite()
            or amount < 0
            or amount > MAX_AMOUNT
            or amount != amount.quantize(Decimal("0.01"))
        ):
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError(
            "Введите неотрицательную сумму с точностью до копеек, не более 9 999 999 999,99."
        ) from None
    with transaction.atomic():
        festival = Festival.objects.select_for_update().get(pk=festival_id)
        owner_id = Application.objects.values_list("owner_id", flat=True).get(
            pk=application_id, festival_id=festival.pk
        )
        users = {
            user.pk: user
            for user in get_user_model()
            .objects.select_for_update()
            .filter(pk__in=[actor.pk, owner_id])
            .order_by("pk")
        }
        employee = users.get(actor.pk)
        owner = users.get(owner_id)
        from django.utils import timezone

        synchronize_locked_festival(festival, at=timezone.now())
        application = Application.objects.select_for_update().get(
            pk=application_id, festival_id=festival.pk
        )
        application.festival = festival
        if owner is not None and application.owner_id == owner.pk:
            application.owner = owner
        if (
            employee is None
            or not employee.is_active
            or not employee.is_staff
            or not employee.has_perm("applications.change_application")
            or owner is None
            or not owner.is_active
            or application.owner_id != owner.pk
            or application.anonymized_at is not None
            or not payment_allowed(application)
        ):
            raise PermissionDenied("Изменение оплаты этой анкеты недоступно.")
        from festivals.access import require_management_locked

        require_management_locked(employee, festival)
        if action == "set" and not (
            expected_audit_id is None
            or (type(expected_audit_id) is int and expected_audit_id > 0)
        ):
            raise ValidationError(
                "Оплата изменилась после открытия страницы. Проверьте актуальную сумму и повторите действие."
            )
        operation, created = PaymentOperation.objects.get_or_create(
            pk=operation_id,
            defaults={
                "application": application,
                "actor": employee,
                "action": action,
                "amount": amount,
                "expected_audit_id": expected_audit_id if action == "set" else None,
            },
        )
        if not created:
            if (
                operation.application_id != application.pk
                or operation.actor_id != employee.pk
                or operation.action != action
                or operation.amount != amount
                or operation.expected_audit_id
                != (expected_audit_id if action == "set" else None)
            ):
                raise ValidationError(
                    "Эта операция уже выполнена с другими данными. Проверьте оплату и повторите действие."
                )
            return PaymentChange(
                application, application.updated_at, False, replayed=True
            )
        latest = (
            application.payment_audit.order_by("-pk")
            .values_list("pk", flat=True)
            .first()
        )
        if action == "set" and expected_audit_id != latest:
            raise ValidationError(
                "Оплата изменилась после открытия страницы. Проверьте актуальную сумму и повторите действие."
            )
        before = application.paid_amount
        previous_updated_at = application.updated_at
        after = {
            "set": amount,
            "add": before + amount,
            "subtract": before - amount,
        }[action]
        if after < 0:
            raise ValidationError("Нельзя вычесть больше внесённой суммы.")
        if after > MAX_AMOUNT:
            raise ValidationError("Полученная сумма превышает допустимое значение.")
        if after == before:
            return PaymentChange(application, previous_updated_at, False)
        application.paid_amount = after
        application.save(update_fields=["paid_amount", "updated_at"])
        AuditEvent.objects.create(
            application=application,
            actor=employee,
            action=action,
            before=before,
            after=after,
        )
        return PaymentChange(application, previous_updated_at, True)
