
import json

from ..whatsapp import WhatsApp
from ..templates import Templates
from ..storage import get_connection
from ..exceptions import MensageriaError

from .conflicts import ConflictService
from .messaging_quota import require_send_context
from .contact_delivery import refresh_contact

from .identity import (
    resolve_contact,
    get_or_create_identity,
    register_alias,
)

from .events import (
    now,
    get_or_create_contact,
)


class Sender:

    def __init__(self, api=None):

        self.api = api or WhatsApp()

    def _register_message(
        self,
        phone,
        response,
        message_type,
        body=None,
        template_name=None
    ):

        messages = response.get("messages", [])

        if not messages or not messages[0].get("id"):
            raise MensageriaError(
                "Resposta da Meta sem identificador da mensagem."
            )

        wamid = messages[0]["id"]

        contacts = response.get("contacts") or []

        wa_id = (
            contacts[0].get("wa_id") or phone
            if contacts else phone
        )

        timestamp = now()

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")


            phone_id = resolve_contact(conn, phone)
            whatsapp_id = resolve_contact(conn, wa_id)

            conflict_id = None

            if (
                phone_id is not None
                and whatsapp_id is not None
                and phone_id != whatsapp_id
            ):

                conflict_id = ConflictService.register(
                    conn=conn,
                    phone_contact_id=phone_id,
                    wa_contact_id=whatsapp_id,
                    phone=phone,
                    wa_id=wa_id,
                    wamid=wamid,
                    payload=response
                )

                # Registra a mensagem no contato
                # identificado pela resposta da Meta.
                contact_id = whatsapp_id

            else:

                contact_id = (
                    phone_id
                    if phone_id is not None
                    else whatsapp_id
                )

                if contact_id is None:

                    contact_id = get_or_create_identity(
                        conn,
                        wa_id,
                        source="meta_response"
                    )

                register_alias(
                    conn,
                    contact_id,
                    phone,
                    source="meta_input"
                )

                register_alias(
                    conn,
                    contact_id,
                    wa_id,
                    source="meta_wa_id"
                )

                from .legacy_phone import preferred_phone
                stored_phone = preferred_phone(conn, contact_id, phone)
                conn.execute("""
                    UPDATE contacts
                    SET
                        phone = ?,
                        wa_id = ?,
                        updated_at = ?
                    WHERE id = ?

                """, (
                    stored_phone,
                    wa_id,
                    timestamp,
                    contact_id
                ))



            conn.execute("""
                INSERT INTO messages (
                    wamid,
                    contact_id,
                    direction,
                    message_type,
                    template_name,
                    body,
                    status,
                    status_at,
                    event_at,
                    payload,
                    created_at,
                    updated_at
                )
                VALUES (
                    ?, ?, 'outbound', ?, ?, ?,
                    'accepted', ?, ?, ?, ?, ?
                )

                ON CONFLICT(wamid) DO UPDATE SET
                    message_type = excluded.message_type,
                    template_name = excluded.template_name,
                    body = excluded.body,
                    payload = excluded.payload,
                    updated_at = excluded.updated_at

            """, (
                wamid,
                contact_id,
                message_type,
                template_name,
                body,
                timestamp,
                timestamp,
                json.dumps(
                    response,
                    ensure_ascii=False
                ),
                timestamp,
                timestamp
            ))

            refresh_contact(conn, contact_id)
            conn.commit()

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

        return {
            "wamid": wamid,
            "phone": phone,
            "wa_id": wa_id,
            "status": "accepted",
            "identity_conflict": conflict_id is not None,
            "conflict_id": conflict_id,
            "response": response
        }


    def send_text(self, phone, message):

        require_send_context()

        phone = self.api.normalize_phone(phone)

        ConflictService().assert_can_send(phone)

        response = self.api.send_text(
            phone=phone,
            message=message
        )

        return self._register_message(
            phone=phone,
            response=response,
            message_type="text",
            body=message
        )


    def send_template(
        self,
        phone,
        template_name,
        parameters=None,
        language="pt_BR",
        components=None
    ):

        phone = self.api.normalize_phone(phone)
        ConflictService().assert_can_send(phone)


        require_send_context()

        manager = Templates(self.api)

        template = manager.get(
            template_name,
            language
        )

        if not template:
            raise MensageriaError(
                f"Template não encontrado: {template_name}"
            )

        if template.get("status") != "APPROVED":
            raise MensageriaError(
                f"Template não aprovado: {template_name}"
            )

        response = self.api.send_template(
            phone=phone,
            template_name=template_name,
            parameters=parameters,
            language=language,
            components=components
        )

        return self._register_message(
            phone=phone,
            response=response,
            message_type="template",
            template_name=template_name,
            body=json.dumps(
                {
                    "parameters": parameters or [],
                    "components": components or []
                },
                ensure_ascii=False
            )
        )

