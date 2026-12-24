"""Limites de entrada e verificação de assinatura; sem acesso à rede ou ao banco."""
import hashlib
import hmac

DEFAULT_BODY_LIMIT = 2 * 1024 * 1024
LOGIN_BODY_LIMIT = 16 * 1024
UPLOAD_BODY_LIMIT = 55 * 1024 * 1024


def valid_webhook_signature(secret, payload, signature):
    if not isinstance(signature, str) or len(signature) != 71 or not signature.isascii():
        return False
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"), payload, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)
