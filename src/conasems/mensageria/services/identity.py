
from datetime import datetime, timezone

from ..exceptions import MensageriaError


def now():

    return datetime.now(timezone.utc).isoformat()


def resolve_contact(conn, identifier):

    identifier = str(identifier).strip()

    rows = conn.execute("""
        SELECT id
        FROM contacts
        WHERE wa_id = ?
           OR phone = ?

        UNION

        SELECT contact_id AS id
        FROM contact_aliases
        WHERE alias = ?

    """, (
        identifier,
        identifier,
        identifier
    )).fetchall()

    if len(rows) > 1:

        raise MensageriaError(
            "Identificador associado a contatos diferentes: "
            + identifier
        )

    return rows[0]["id"] if rows else None


def register_alias(
    conn,
    contact_id,
    identifier,
    source="manual"
):

    identifier = str(identifier).strip()

    if not identifier:

        raise MensageriaError(
            "Identificador vazio."
        )

    existing_id = resolve_contact(
        conn,
        identifier
    )

    if (
        existing_id is not None
        and existing_id != contact_id
    ):

        raise MensageriaError(
            "Alias pertence a outro contato."
        )

    conn.execute("""
        INSERT INTO contact_aliases (
            contact_id,
            alias,
            source,
            created_at
        )
        VALUES (?, ?, ?, ?)

        ON CONFLICT(alias) DO NOTHING

    """, (
        contact_id,
        identifier,
        source,
        now()
    ))


def get_or_create_identity(
    conn,
    identifier,
    name=None,
    source="whatsapp"
):

    identifier = str(identifier).strip()

    if not identifier:

        raise MensageriaError(
            "Identificador vazio."
        )

    contact_id = resolve_contact(
        conn,
        identifier
    )

    timestamp = now()

    if contact_id is None:

        cursor = conn.execute("""
            INSERT INTO contacts (
                wa_id,
                phone,
                name,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?)

        """, (
            identifier,
            identifier,
            name,
            timestamp,
            timestamp
        ))

        contact_id = cursor.lastrowid

    elif name:

        conn.execute("""
            UPDATE contacts
            SET
                name = ?,
                updated_at = ?
            WHERE id = ?

        """, (
            name,
            timestamp,
            contact_id
        ))

    register_alias(
        conn,
        contact_id,
        identifier,
        source
    )

    return contact_id


def brazilian_candidates(identifier):

    identifier = str(identifier)

    candidates = {identifier}

    if (
        len(identifier) == 13
        and identifier.startswith("55")
        and identifier[4] == "9"
        and identifier[5] in "6789"
    ):

        candidates.add(
            identifier[:4] + identifier[5:]
        )

    elif (
        len(identifier) == 12
        and identifier.startswith("55")
        and identifier[4] in "6789"
    ):

        candidates.add(
            identifier[:4] + "9" + identifier[4:]
        )

    return sorted(candidates)

