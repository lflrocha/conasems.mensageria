from functools import wraps

from flask import abort

from flask_login import (
    current_user,
    login_required
)


ROLE_LABELS = {
    "admin": "Administrador",
    "manager": "Gestor",
    "operator": "Atendente",
    "viewer": "Consulta"
}


ROLE_PERMISSIONS = {

    "admin": {
        "*"
    },

    "manager": {
        "dashboard.view",
        "reports.view",

        "contacts.view",
        "contacts.manage",
        "contacts.consent.grant",
        "contacts.consent.revoke",

        "templates.view",

        "messages.view",
        "messages.history",
        "messages.workflow",
        "messages.reply",
        "account.password",
        "messages.quick.manage",
        "messages.indicators",

        "campaigns.view",
        "campaigns.create",
        "campaigns.edit",
        "campaigns.import",
        "campaigns.approve",
        "campaigns.schedule",
        "campaigns.pause",
        "campaigns.resume",
        "campaigns.cancel",
        "campaigns.finish",

        "finance.view",
        "operation.view",
        "analytics.view",
        "finance.approve_budget",
        "finance.audit",
        "finance.reconcile",

        "occurrences.view",

        "groups.view",
        "groups.manage",
        "groups.delete",
    },

    "operator": {
        "messages.view",
        "messages.workflow",
        "messages.reply",
        "account.password"
    },

    "viewer": {
        "dashboard.view",
        "reports.view",
        "analytics.view",
        "account.password"
    }
}


def has_permission(user, permission):

    if not user.is_authenticated:
        return False

    if not user.is_active:
        return False

    permissions = ROLE_PERMISSIONS.get(
        user.role,
        set()
    )

    return (
        "*" in permissions
        or permission in permissions
    )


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
