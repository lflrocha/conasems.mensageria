"""Permissão de resposta por usuário; cadastro e autenticação existentes preservados."""
DDL = """
CREATE TABLE IF NOT EXISTS admin_reply_permissions (
    user_id INTEGER PRIMARY KEY REFERENCES admin_users(id),
    granted_by INTEGER NOT NULL REFERENCES admin_users(id),
    granted_at TEXT NOT NULL
);
"""
