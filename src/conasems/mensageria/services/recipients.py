import hashlib
import csv
import json

from ..storage import get_connection

from ..exceptions import (
    MensageriaError,
    InvalidPhoneError,
)

from .contacts import ContactService
from .contact_delivery import block_kind
from .retry_gate import is_retry_set
from .conflicts import ConflictService

from .identity import (
    now,
    brazilian_candidates,
    resolve_contact,
)

from .template_variables import TemplateVariables
from .admin_users import AdminUserService
from .groups import GroupService
from .campaign_collection_creation import collection_for_set, cross_set_duplicate


class RecipientService:

    @staticmethod
    def _get_campaign(conn, campaign_id, draft_only=False):

        row = conn.execute("""
            SELECT *
            FROM campaigns
            WHERE id = ?
        """, (campaign_id,)).fetchone()

        if not row:

            raise MensageriaError(
                "Campanha nao encontrada."
            )

        if draft_only and row["status"] != "draft":

            raise MensageriaError(
                "Somente campanhas em rascunho "
                "podem ser modificadas."
            )

        return dict(row)

    @staticmethod
    def _get_template(conn, campaign):

        row = conn.execute("""
            SELECT *
            FROM templates
            WHERE name = ?
              AND language = ?
            ORDER BY updated_at DESC
            LIMIT 1
        """, (
            campaign["template_name"],
            campaign["language"]
        )).fetchone()

        if not row:

            raise MensageriaError(
                "Template nao encontrado na base local."
            )

        template = dict(row)

        template["components"] = json.loads(
            template.get("components") or "[]"
        )

        return template

    @staticmethod
    def _get_parameters(row, mappings):

        parameters = []

        for mapping in mappings:

            if mapping.startswith("@"):

                field = mapping[1:]

                if field not in row:

                    raise MensageriaError(
                        f"Coluna nao encontrada: {field}"
                    )

                value = row.get(field) or ""

            else:

                value = mapping

            parameters.append(value.strip())

        return parameters

    @staticmethod
    def eligibility(conn, contact):

        kind = block_kind(conn, contact["id"])
        if kind:
            return False, "blocked_"+kind

        if not contact["opt_in"]:

            return False, "without_consent"

        phone = contact["phone"]

        if not phone:

            return False, "missing_phone"

        try:

            ContactService.normalize_phone(phone)

        except InvalidPhoneError:

            return False, "invalid_phone"

        if ConflictService.has_pending(conn, phone):

            return False, "identity_conflict"

        for candidate in brazilian_candidates(phone):

            candidate_id = resolve_contact(
                conn,
                candidate
            )

            if (
                candidate_id is not None
                and candidate_id != contact["id"]
            ):

                return False, "possible_duplicate"

        return True, None

    def template_info(self, campaign_id):

        conn = get_connection()

        try:

            campaign = self._get_campaign(
                conn,
                campaign_id
            )

            template = self._get_template(
                conn,
                campaign
            )

            variables = TemplateVariables(template)

            return {
                "campaign_id": campaign_id,
                "template": template["name"],
                "language": template["language"],
                "status": template["status"],
                "category": template["category"],
                "body": variables.body,
                "variables": variables.count,
                "positions": variables.positions
            }

        finally:

            conn.close()

    def import_csv(
        self,
        campaign_id,
        filename,
        mappings,
        dry_run=False,
        actor=None,
        group_id=None,
        new_group_name=None,
        expected_report=None,
        expected_template_fingerprint=None
    ):

        result = {
            "campaign_id": campaign_id,
            "total": 0,
            "inserted": 0,
            "updated": 0,
            "new_contacts": 0,
            "existing_contacts": 0,
            "group_id": None,
            "group_added": 0,
            "duplicates": 0,
            "cross_set_duplicates": 0,
            "phones_normalized": 0,
            "legacy_mobile_corrected": 0,
            "invalid": 0,
            "eligible": 0,
            "without_consent": 0,
            "blocked_error": 0,
            "blocked_manual": 0,
            "identity_conflict": 0,
            "possible_duplicate": 0,
            "missing_phone": 0,
            "invalid_phone": 0,
            "errors": [],
            "dry_run": dry_run
        }

        seen = set()
        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            campaign = self._get_campaign(
                conn,
                campaign_id,
                draft_only=True
            )

            if is_retry_set(conn,campaign_id):
                raise MensageriaError("Conjunto de reprocessamento não permite importação de novos destinatários.")
            collection = collection_for_set(conn, campaign_id)
            collection_id = collection["id"] if collection else None
            if collection and (campaign["template_name"], campaign["language"]) != (
                collection["template_name"], collection["language"]
            ):
                raise MensageriaError("Template divergente da campanha consolidada.")

            template = self._get_template(
                conn,
                campaign
            )

            if template["status"] != "APPROVED":

                raise MensageriaError(
                    "O template nao esta aprovado."
                )



            if expected_template_fingerprint is not None:

                payload = {
                    "name": template["name"],
                    "language": template["language"],
                    "category": template["category"],
                    "status": template["status"],
                    "components": template["components"]
                }

                fingerprint = hashlib.sha256(
                    json.dumps(
                        payload,
                        sort_keys=True,
                        ensure_ascii=False
                    ).encode("utf-8")
                ).hexdigest()

                if fingerprint != expected_template_fingerprint:

                    raise MensageriaError(
                        "Template modificado desde a validacao."
                    )

            variables = TemplateVariables(template)

            if len(mappings) != variables.count:


                raise MensageriaError(
                    f"O template exige {variables.count} "
                    "variaveis."
                )

            with open(
                filename,
                encoding="utf-8-sig",
                newline=""
            ) as file:

                sample = file.read(4096)
                file.seek(0)

                try:

                    dialect = csv.Sniffer().sniff(
                        sample,
                        delimiters=";,\t"
                    )

                except csv.Error:

                    dialect = csv.excel

                reader = csv.DictReader(
                    file,
                    dialect=dialect
                )

                fields = reader.fieldnames or []

                if "telefone" not in fields:

                    raise MensageriaError(
                        "Coluna telefone obrigatoria."
                    )

                for mapping in mappings:

                    if (
                        mapping.startswith("@")
                        and mapping[1:] not in fields
                    ):

                        raise MensageriaError(
                            f"Coluna inexistente: {mapping}"
                        )

                for row in reader:

                    result["total"] += 1

                    try:

                        raw_phone = row.get("telefone")
                        phone, corrected = ContactService.normalize_input_phone_info(raw_phone)
                        result["phones_normalized"] += int(str(raw_phone or "").strip() != phone)
                        result["legacy_mobile_corrected"] += int(corrected)

                        name = (
                            row.get("nome") or ""
                        ).strip()

                        parameters = self._get_parameters(
                            row,
                            mappings
                        )

                        variables.validate(parameters)

                    except (
                        InvalidPhoneError,
                        MensageriaError
                    ) as exc:

                        result["invalid"] += 1

                        if len(result["errors"]) < 200:

                            result["errors"].append({
                                "line": reader.line_num,
                                "error": str(exc)
                            })

                        continue



                    conn.execute("SAVEPOINT import_contact")

                    try:

                        existing_id = resolve_contact(
                            conn,
                            phone
                        )

                        if existing_id in seen:

                            conn.execute(
                                "RELEASE import_contact"
                            )

                            result["duplicates"] += 1
                            continue

                        saved = ContactService._upsert(
                            conn,
                            phone,
                            name
                        )

                        if cross_set_duplicate(conn, collection_id, campaign_id,
                                               saved["contact"]["id"]):
                            conn.execute("ROLLBACK TO import_contact")
                            conn.execute("RELEASE import_contact")
                            result["cross_set_duplicates"] += 1
                            continue

                    except (
                        InvalidPhoneError,
                        MensageriaError
                    ) as exc:

                        conn.execute(
                            "ROLLBACK TO import_contact"
                        )

                        conn.execute(
                            "RELEASE import_contact"
                        )

                        result["invalid"] += 1

                        if len(result["errors"]) < 200:

                            result["errors"].append({
                                "line": reader.line_num,
                                "error": str(exc)
                            })

                        continue

                    else:

                        conn.execute(
                            "RELEASE import_contact"
                        )



                    contact = saved["contact"]
                    contact_id = contact["id"]

                    seen.add(contact_id)

                    if saved["created"]:

                        result["new_contacts"] += 1
                    else:

                        result["existing_contacts"] += 1

                    existing = conn.execute("""
                        SELECT id, status, attempts, message_id
                        FROM campaign_recipients
                        WHERE campaign_id = ?
                          AND contact_id = ?
                    """, (
                        campaign_id,
                        contact_id
                    )).fetchone()

                    if existing and (
                        existing["status"] != "pending"
                        or existing["attempts"] != 0
                        or existing["message_id"] is not None
                    ):
                        raise MensageriaError(
                            "Destinatario fora do estado pending."
                        )

                    # Não adiciona contatos bloqueados à nova lista de disparos.
                    # A revisão de importação continua mostrando a quantidade.
                    if block_kind(conn, contact_id):
                        continue

                    timestamp = now()

                    conn.execute("""
                        INSERT INTO campaign_recipients (
                            campaign_id,
                            contact_id,
                            parameters,
                            status,
                            created_at,
                            updated_at
                        )
                        VALUES (?, ?, ?, 'pending', ?, ?)

                        ON CONFLICT(
                            campaign_id,
                            contact_id
                        )
                        DO UPDATE SET
                            parameters = excluded.parameters,
                            updated_at = excluded.updated_at

                    """, (
                        campaign_id,
                        contact_id,
                        json.dumps(
                            parameters,
                            ensure_ascii=False
                        ),
                        timestamp,
                        timestamp
                    ))

                    if existing:

                        result["updated"] += 1

                    else:

                        result["inserted"] += 1

            # Avalia a elegibilidade depois de importar
            # todos os contatos, inclusive possiveis
            # duplicidades identificadas posteriormente.

            for contact_id in seen:

                contact = conn.execute("""
                    SELECT *
                    FROM contacts
                    WHERE id = ?
                """, (contact_id,)).fetchone()

                eligible, reason = self.eligibility(
                    conn,
                    dict(contact)
                )

                if eligible:

                    result["eligible"] += 1

                else:

                    result[reason] += 1

            conn.execute("""
                UPDATE campaigns
                SET updated_at = ?
                WHERE id = ?
            """, (
                now(),
                campaign_id
            ))


            if group_id is not None and new_group_name:

                raise MensageriaError(
                    "Selecione um grupo existente "
                    "ou informe um novo grupo."
                )

            if group_id is not None or new_group_name:

                if not actor:

                    raise MensageriaError(
                        "Informe o operador responsavel."
                    )

                if not seen:

                    raise MensageriaError(
                        "Nenhum contato valido para "
                        "associar ao grupo."
                    )

                if new_group_name:

                    name, description = (
                        GroupService.validate(
                            new_group_name,
                            ""
                        )
                    )

                    exists = conn.execute("""
                        SELECT id
                        FROM contact_groups
                        WHERE name = ?
                    """, (name,)).fetchone()

                    if exists:

                        raise MensageriaError(
                            "Ja existe um grupo "
                            "com esse nome."
                        )

                    timestamp = now()

                    cursor = conn.execute("""
                        INSERT INTO contact_groups (
                            name,
                            description,
                            created_by,
                            created_at,
                            updated_at
                        )
                        VALUES (?, ?, ?, ?, ?)
                    """, (
                        name,
                        description,
                        actor["username"],
                        timestamp,
                        timestamp
                    ))

                    group_id = cursor.lastrowid

                    GroupService._audit(
                        conn,
                        actor,
                        "group.create",
                        {
                            "group_id": group_id,
                            "campaign_id": campaign_id
                        }
                    )

                else:

                    GroupService._get(
                        conn,
                        group_id
                    )

                added = 0
                timestamp = now()

                for contact_id in sorted(seen):

                    cursor = conn.execute("""
                        INSERT INTO contact_group_members (
                            group_id,
                            contact_id,
                            added_by,
                            created_at
                        )
                        VALUES (?, ?, ?, ?)

                        ON CONFLICT(
                            group_id,
                            contact_id
                        )
                        DO NOTHING
                    """, (
                        group_id,
                        contact_id,
                        actor["username"],
                        timestamp
                    ))

                    added += cursor.rowcount

                result["group_id"] = group_id
                result["group_added"] = added

            comparison_fields = (
                "total",
                "inserted",
                "updated",
                "new_contacts",
                "existing_contacts",
                "duplicates",
                "phones_normalized",
                "legacy_mobile_corrected",
                "invalid",
                "eligible",
                "without_consent",
                "blocked_error",
                "blocked_manual",
                "identity_conflict",
                "possible_duplicate",
                "missing_phone",
                "invalid_phone",
                "group_added"
            )

            if collection_id is not None:
                comparison_fields += ("cross_set_duplicates",)

            if expected_report is not None:

                if any(
                    result[key]
                    != expected_report.get(key)

                    for key in comparison_fields
                ):

                    raise MensageriaError(
                        "Os dados mudaram desde a "
                        "pre-validacao. Valide novamente."
                    )

            if actor and not dry_run:

                AdminUserService.audit(
                    conn,
                    action="campaign.import_recipients",
                    outcome="success",
                    user_id=actor["id"],
                    username=actor["username"],
                    details={
                        "campaign_id": campaign_id,
                        "group_id": result["group_id"],
                        **{
                            key: result[key]
                            for key in comparison_fields
                        }
                    }
                )

            if dry_run:

                conn.rollback()

            else:

                conn.commit()

            return result



        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def list(
        self,
        campaign_id,
        limit=100,
        offset=0,
        only_eligible=False
    ):

        conn = get_connection()

        try:

            self._get_campaign(
                conn,
                campaign_id
            )

            rows = conn.execute("""
                SELECT
                    r.*,
                    c.id AS identity_id,
                    c.name,
                    c.phone,
                    c.wa_id,
                    c.opt_in
                FROM campaign_recipients r
                JOIN contacts c
                    ON c.id = r.contact_id
                WHERE r.campaign_id = ?
                ORDER BY r.id
            """, (campaign_id,))

            results = []
            position = 0

            for row in rows:

                recipient = dict(row)

                recipient["parameters"] = json.loads(
                    recipient["parameters"]
                )

                contact = {
                    "id": recipient["identity_id"],
                    "phone": recipient["phone"],
                    "opt_in": recipient["opt_in"]
                }

                eligible, reason = self.eligibility(
                    conn,
                    contact
                )

                recipient["eligible"] = eligible
                recipient["eligibility_reason"] = reason

                if only_eligible and not eligible:

                    continue

                if position >= max(0, offset):

                    results.append(recipient)

                position += 1

                if len(results) >= max(1, limit):

                    break

            return results

        finally:

            conn.close()

    def preview(self, campaign_id, recipient_id):

        conn = get_connection()

        try:

            campaign = self._get_campaign(
                conn,
                campaign_id
            )

            template = self._get_template(
                conn,
                campaign
            )

            row = conn.execute("""
                SELECT
                    r.*,
                    c.name,
                    c.phone
                FROM campaign_recipients r
                JOIN contacts c
                    ON c.id = r.contact_id
                WHERE r.id = ?
                  AND r.campaign_id = ?
            """, (
                recipient_id,
                campaign_id
            )).fetchone()

            if not row:

                raise MensageriaError(
                    "Destinatario nao encontrado."
                )

            parameters = json.loads(
                row["parameters"]
            )

            variables = TemplateVariables(template)

            return {
                "recipient_id": recipient_id,
                "name": row["name"],
                "phone": row["phone"],
                "template_status": template["status"],
                "parameters": parameters,
                "message": variables.render(parameters)
            }

        finally:

            conn.close()

    def remove(self, campaign_id, recipient_id):

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            self._get_campaign(
                conn,
                campaign_id,
                draft_only=True
            )

            cursor = conn.execute("""
                DELETE FROM campaign_recipients
                WHERE id = ?
                  AND campaign_id = ?
                  AND status = 'pending'
                  AND message_id IS NULL
                  AND attempts = 0
            """, (
                recipient_id,
                campaign_id
            ))

            if not cursor.rowcount:

                raise MensageriaError(
                    "Destinatario nao encontrado "
                    "ou nao pode ser removido."
                )

            conn.execute("""
                UPDATE campaigns
                SET updated_at = ?
                WHERE id = ?
            """, (
                now(),
                campaign_id
            ))

            conn.commit()

            return True

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def statistics(self, campaign_id):

        conn = get_connection()

        try:

            self._get_campaign(conn, campaign_id)

            rows = conn.execute("""
                SELECT
                    c.id,
                    c.phone,
                    c.opt_in
                FROM campaign_recipients r
                JOIN contacts c
                    ON c.id = r.contact_id
                WHERE r.campaign_id = ?
            """, (campaign_id,))

            result = {
                "total": 0,
                "eligible": 0,
                "without_consent": 0,
                "blocked_error": 0,
                "blocked_manual": 0,
                "identity_conflict": 0,
                "possible_duplicate": 0,
                "missing_phone": 0,
                "invalid_phone": 0
            }

            for row in rows:

                result["total"] += 1

                eligible, reason = self.eligibility(
                    conn,
                    dict(row)
                )

                if eligible:

                    result["eligible"] += 1

                else:

                    result[reason] += 1

            return result

        finally:

            conn.close()
