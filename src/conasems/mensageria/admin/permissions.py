from functools import wraps

from flask import abort

from flask_login import (
    current_user,
    login_required
)


from ..access_policy import ROLE_LABELS, ROLE_PERMISSIONS, role_allowed, export_allowed


def has_permission(user, permission):
    return bool(user.is_authenticated and user.is_active and role_allowed(user.role,permission))


def can_export(user, kind):
    return bool(user.is_authenticated and user.is_active and export_allowed(user.role,kind))


def permission_required(permission):

    def decorator(function):

        @wraps(function)
        @login_required
        def wrapped(*args, **kwargs):

            if not has_permission(
                current_user,
                permission
            ):

                abort(403)

            return function(
                *args,
                **kwargs
            )

        return wrapped

    return decorator
