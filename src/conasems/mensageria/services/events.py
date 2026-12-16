
import json

from datetime import datetime, timezone

from .identity import get_or_create_identity
from .campaign_status import CampaignStatusService

from ..config import Config
from ..storage import get_connection
from .pricing import PricingService




STATUS_ORDER = {
    "pending": 0,
    "accepted": 1,
    "sent": 2,
    "delivered": 3,
    "read": 4,
}


def now():

    return datetime.now(timezone.utc).isoformat()


def event_datetime(timestamp):

    if timestamp is None:
        return now()

    return datetime.fromtimestamp(
        int(timestamp),
        timezone.utc
    ).isoformat()


def serialize(value):

    return json.dumps(
        value,
        ensure_ascii=False
    )

def get_or_create_contact(conn, wa_id, name=None):

    return get_or_create_identity(
        conn,
        identifier=wa_id,
        name=name,
        source="webhook"
    )


def process_message(conn, message, contacts):

    wa_id = message.get("from")
    wamid = message.get("id")

    if not wa_id or not wamid:
        raise ValueError("Mensagem sem identificador")

    contact_id = get_or_create_contact(
        conn,
        wa_id,
        contacts.get(wa_id)
    )

    message_type = message.get("type")
    body = None

    if message_type == "text":

        body = message.get(
            "text", {}
        ).get("body")

    timestamp = now()
    event_at = event_datetime(
        message.get("timestamp")
    )

    conn.execute("""
        INSERT INTO messages (
            wamid,
            contact_id,
            direction,
            message_type,
            body,
            status,
            status_at,
            event_at,
            payload,
            created_at,
            updated_at
        )
        VALUES (
            ?, ?, 'inbound', ?, ?,
            'received', ?, ?, ?, ?, ?
        )

        ON CONFLICT(wamid) DO NOTHING

    """, (
        wamid,
        contact_id,
        message_type,
        body,
        event_at,
        event_at,
        serialize(message),
        timestamp,
        timestamp
    ))

    from .optout import process_opt_out

    process_opt_out(
        conn,
        contact_id,
        message
    )


def should_update_status(
    current,
    incoming,
    current_at,
    incoming_at
):

    if incoming == "failed":

        return (
            current not in ("delivered", "read")
            and (
                not current_at
                or incoming_at >= current_at
            )
        )

    if current == "failed":

        return (
            incoming in ("delivered", "read")
            or (
                incoming == "sent"
                and incoming_at > (current_at or "")
            )
        )

    current_rank = STATUS_ORDER.get(current, -1)
    incoming_rank = STATUS_ORDER.get(incoming, -1)

    if incoming_rank > current_rank:
        return True

    if incoming_rank == current_rank:

        return incoming_at >= (current_at or "")

    return False


def process_status(conn, status):

    wamid = status.get("id")
    recipient = status.get("recipient_id")
    current_status = status.get("status")

    if not all((wamid, recipient, current_status)):
        raise ValueError("Status incompleto")

    contact_id = get_or_create_contact(
        conn,
        recipient
    )

    event_at = event_datetime(
        status.get("timestamp")
    )

    timestamp = now()

    conn.execute("""
        INSERT INTO messages (
            wamid,
            contact_id,
            direction,
            status,
            status_at,
            created_at,
            updated_at
        )
        VALUES (
            ?, ?, 'outbound', ?, ?, ?, ?
        )

        ON CONFLICT(wamid) DO NOTHING

    """, (
        wamid,
        contact_id,
        current_status,
        event_at,
        timestamp,
        timestamp
    ))

    row = conn.execute("""
        SELECT id, status, status_at
        FROM messages
        WHERE wamid = ?
    """, (wamid,)).fetchone()

    if should_update_status(
        row["status"],
        current_status,
        row["status_at"],
        event_at
    ):

        conn.execute("""
            UPDATE messages
            SET
                status = ?,
                status_at = ?,
                updated_at = ?
            WHERE id = ?
        """, (
            current_status,
            event_at,
            timestamp,
            row["id"]
        ))

    errors = status.get("errors") or []
    error = errors[0] if errors else {}

    conn.execute("""
        INSERT INTO message_status (
            message_id,
            status,
            event_at,
            error_code,
            error_message,
            payload,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)

        ON CONFLICT(
            message_id,
            status,
            event_at
        ) DO NOTHING

    """, (
        row["id"],
        current_status,
        event_at,
        error.get("code"),
        error.get("message") or error.get("title"),
        serialize(status),
        timestamp
    ))


    status_row = conn.execute("""
        SELECT id
        FROM message_status

        WHERE message_id = ?
          AND status = ?
          AND event_at = ?

    """, (
        row["id"],
        current_status,
        event_at
    )).fetchone()

    if status_row:

        PricingService.process(
            conn,
            status_row["id"]
        )

    CampaignStatusService.sync_message(
        conn,
        row["id"]
    )



def process_payload(conn, payload):

    for entry in payload.get("entry", []):

        for change in entry.get("changes", []):

            if change.get("field") != "messages":
                continue

            value = change.get("value", {})

            metadata = value.get("metadata", {})

            phone_number_id = str(
                metadata.get("phone_number_id", "")
            )

            # Ignora eventos de teste ou outros números.
            if phone_number_id != str(
                Config.PHONE_NUMBER_ID
            ):
                continue

            contacts = {}

            for contact in value.get("contacts", []):

                contacts[contact.get("wa_id")] = (
                    contact.get("profile", {}).get("name")
                )

            for message in value.get("messages", []):

                process_message(
                    conn,
                    message,
                    contacts
                )

            for status in value.get("statuses", []):

                process_status(
                    conn,
                    status
                )


def process_pending(limit=100):

    conn = get_connection()

    processed = 0
    failed = 0

    try:

        conn.execute("PRAGMA foreign_keys = ON")

        rows = conn.execute("""
            SELECT id
            FROM webhook_events
            WHERE processed_at IS NULL
                AND processing_error IS NULL
            ORDER BY id
            LIMIT ?
        """, (limit,)).fetchall()

        for row in rows:

            event_id = row["id"]

            try:

                conn.execute("BEGIN IMMEDIATE")

                event = conn.execute("""
                    SELECT payload
                    FROM webhook_events
                    WHERE id = ?
                      AND processed_at IS NULL
                """, (event_id,)).fetchone()

                if event is None:

                    conn.rollback()
                    continue

                payload = json.loads(
                    event["payload"]
                )

                process_payload(conn, payload)

                conn.execute("""
                    UPDATE webhook_events
                    SET
                        processed_at = ?,
                        processing_error = NULL
                    WHERE id = ?
                """, (
                    now(),
                    event_id
                ))

                conn.commit()

                processed += 1

            except Exception as exc:

                conn.rollback()

                conn.execute("""
                    UPDATE webhook_events
                    SET processing_error = ?
                    WHERE id = ?
                """, (
                    str(exc),
                    event_id
                ))

                conn.commit()

                failed += 1

    finally:

        conn.close()

    return {
        "processed": processed,
        "failed": failed
    }

