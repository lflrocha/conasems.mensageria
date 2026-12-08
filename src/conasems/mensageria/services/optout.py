
import unicodedata

from .events import now


OPT_OUT_KEYWORDS = {
    "SAIR",
    "PARAR",
    "CANCELAR",
    "STOP",
    "DESCADASTRAR",
    "CANCELAR NOTIFICACOES",
    "PARAR NOTIFICACOES",
    "NAO QUERO RECEBER MENSAGENS",
    "NAO QUERO MAIS RECEBER MENSAGENS",
    "NAO QUERO RECEBER NOTIFICACOES",
}


def normalize_text(text):

    text = str(text or "").strip().upper()

    text = unicodedata.normalize("NFKD", text)

    text = "".join(
        char for char in text
        if not unicodedata.combining(char)
    )

    text = text.strip(" .!?")

    return " ".join(text.split())


def is_opt_out(text):

    return normalize_text(text) in OPT_OUT_KEYWORDS


def process_opt_out(
    conn,
    contact_id,
    message
):

    if message.get("type") != "text":
        return False

    text = message.get("text", {}).get("body", "")

    if not is_opt_out(text):
        return False

    wamid = message.get("id")

    if not wamid:
        return False

    from .events import event_datetime

    event_at = event_datetime(
        message.get("timestamp")
    )

    evidence = f"whatsapp:{wamid}"

    existing = conn.execute("""
        SELECT id
        FROM contact_consents
        WHERE source = 'whatsapp'
          AND action = 'opt_out'
          AND evidence = ?
        LIMIT 1
    """, (evidence,)).fetchone()

    if existing:
        return False

    conn.execute("""
        INSERT INTO contact_consents (
            contact_id,
            action,
            source,
            evidence,
            created_at
        )
        VALUES (?, 'opt_out', 'whatsapp', ?, ?)
    """, (
        contact_id,
        evidence,
        event_at
    ))

    latest = conn.execute("""
        SELECT action
        FROM contact_consents
        WHERE contact_id = ?
        ORDER BY created_at DESC, id DESC
        LIMIT 1
    """, (contact_id,)).fetchone()

    conn.execute("""
        UPDATE contacts
        SET
            opt_in = ?,
            opt_out_at = CASE
                WHEN opt_out_at IS NULL
                  OR opt_out_at < ?
                THEN ?
                ELSE opt_out_at
            END,
            updated_at = ?
        WHERE id = ?
    """, (
        int(latest["action"] == "opt_in"),
        event_at,
        event_at,
        now(),
        contact_id
    ))

    return True

