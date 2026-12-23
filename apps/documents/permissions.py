"""Who may do what with an e-book, beyond seeing it (see selectors)."""
from apps.core.constants import Role


def can_download(user):
    """Lecturers read in the app only; everyone else with access may download."""
    return user.is_super_admin or user.role in (Role.STUDENT, Role.HOD)


def can_delete(user):
    """Only the system administrator."""
    return user.is_super_admin
