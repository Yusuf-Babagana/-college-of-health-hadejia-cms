"""One place to write an audit-log entry for a sensitive action."""
from .models import AuditLog


def record(request, action, target, description):
    """``target`` is the model instance acted on. REMOTE_ADDR only - the
    X-Forwarded-For header is whatever the client chose to send."""
    return AuditLog.objects.create(
        actor=request.user,
        action=action,
        target_type=target._meta.label,
        target_id=str(target.pk),
        description=description[:255],
        ip_address=request.META.get('REMOTE_ADDR') or None,
    )
