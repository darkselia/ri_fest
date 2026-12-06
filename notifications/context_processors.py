from .access import can_manage_notifications


def notification_access(request):
    return {"can_manage_notifications": can_manage_notifications(request.user)}
