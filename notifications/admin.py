from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import NotificationDelivery, NotificationEvent


class NotificationReadOnlyAdmin(ModelAdmin):
    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(NotificationEvent)
class NotificationEventAdmin(NotificationReadOnlyAdmin):
    list_display = ("id", "application", "event_type", "created_at")
    list_filter = ("event_type", "application__festival")
    readonly_fields = ("application", "actor", "event_type", "created_at")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .exclude(application__status="draft")
            .select_related("application", "application__festival")
        )


@admin.register(NotificationDelivery)
class NotificationDeliveryAdmin(NotificationReadOnlyAdmin):
    list_display = (
        "id",
        "event",
        "recipient",
        "channel",
        "status",
        "attempts",
        "dispatch",
        "next_attempt",
    )
    list_filter = ("channel", "status", "event__application__festival")
    readonly_fields = (
        "event",
        "recipient",
        "channel",
        "status",
        "attempts",
        "last_error",
        "dispatch",
        "next_attempt",
    )

    @admin.display(description="Следующая попытка")
    def next_attempt(self, obj):
        return (
            obj.dispatch.next_attempt_at
            if obj.dispatch_id and obj.dispatch.status == "pending"
            else None
        )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .exclude(event__application__status="draft")
            .select_related(
                "event", "recipient", "dispatch", "event__application__festival"
            )
        )
