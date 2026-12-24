
import csv
import re
import phonenumbers

from ..storage import get_connection

from .identity import (
    resolve_contact,
    get_or_create_identity,
    register_alias,
    brazilian_candidates,
)

from ..exceptions import (
    InvalidPhoneError,
    MensageriaError,
)

from .events import now


class ContactService:

    @staticmethod
    def normalize_phone(phone):

        raw = str(phone or "").strip()

        if not re.fullmatch(r"\+?[\d\s().-]+", raw):
            raise InvalidPhoneError(
                "Formato de telefone inválido."
            )

        digits = re.sub(r"[^0-9]", "", raw)

        if raw.startswith("+"):
            value = "+" + digits

        elif (
            digits.startswith("55")
            and len(digits) in (12, 13)
        ):
            value = "+" + digits

        elif len(digits) in (10, 11):
            value = "+55" + digits

        else:
            raise InvalidPhoneError(
                "Informe o DDD e o telefone, "
                "ou o número internacional com +."
            )

        try:

            parsed = phonenumbers.parse(value, None)

        except phonenumbers.NumberParseException as exc:

            raise InvalidPhoneError(
                "Não foi possível interpretar o telefone."
            ) from exc

        if not phonenumbers.is_valid_number(parsed):

            raise InvalidPhoneError(
                "Número de telefone inválido."
            )

        return phonenumbers.format_number(
            parsed,
            phonenumbers.PhoneNumberFormat.E164
        ).lstrip("+")



    @classmethod
    def normalize_input_phone(cls, phone):
        """Normalize new contact inputs; repair only unambiguous legacy BR mobiles.

        Deliberately separate from normalize_phone, used for already stored
        destinations, financial controls and consent.
        """
        return cls.normalize_input_phone_info(phone)[0]

    @classmethod
    def normalize_input_phone_info(cls, phone):
        raw = str(phone or "").strip()
        try:
            normalized = cls.normalize_phone(raw)
            return normalized, False
        except InvalidPhoneError as original:
            if not re.fullmatch(r"\+?[0-9\s().-]+", raw):
                raise
            digits = re.sub(r"[^0-9]", "", raw)
            if raw.startswith("+"):
                national = digits[2:] if digits.startswith("55") and len(digits) == 12 else ""
            elif len(digits) == 10:
                national = digits
            elif len(digits) == 12 and digits.startswith("55"):
                national = digits[2:]
            else:
                national = ""
            if len(national) != 10 or national[2] not in "6789":
                raise
            candidate = "55" + national[:2] + "9" + national[2:]
            try:
                normalized = cls.normalize_phone(candidate)
                parsed = phonenumbers.parse("+" + normalized, None)
                if (parsed.country_code != 55
                        or phonenumbers.number_type(parsed) != phonenumbers.PhoneNumberType.MOBILE
                        or normalized != candidate):
                    raise original
            except (InvalidPhoneError, phonenumbers.NumberParseException):
                raise original from None
            return normalized, True


    @staticmethod
    def _upsert(conn, phone, name=None):

        name = (name or "").strip() or None

        if name and len(name) > 200:

            raise MensageriaError(
                "Nome excede 200 caracteres."
            )

        existing_id = resolve_contact(
            conn,
            phone
        )

        candidates = set()

        for identifier in brazilian_candidates(phone):

            candidate_id = resolve_contact(
                conn,
                identifier
            )

            if candidate_id is not None:

                candidates.add(candidate_id)

        if candidates - {existing_id}:

            raise MensageriaError(
                "Possivel duplicidade de identidade. "
                "Verifique os contatos existentes."
            )

        if existing_id is None:

            contact_id = get_or_create_identity(
                conn,
                identifier=phone,
                name=name,
                source="import"
            )

        else:

            contact_id = existing_id

            conn.execute("""
                UPDATE contacts

                SET
                    name = CASE

                        WHEN name IS NULL
                          OR TRIM(name) = ''

                        THEN ?

                        ELSE name

                    END,

                    phone = CASE

                        WHEN phone IS NULL
                          OR TRIM(phone) = ''

                        THEN ?

                        ELSE phone

                    END,

                    updated_at = ?

                WHERE id = ?

            """, (
                name,
                phone,
                now(),
                contact_id
            ))

            # A equivalência precisa existir antes da importação atual.
            from .legacy_phone import auto_promote
            auto_promote(conn, contact_id, phone)

            register_alias(
                conn,
                contact_id,
                phone,
                source="import"
            )

        row = conn.execute("""
            SELECT *
            FROM contacts
            WHERE id = ?
        """, (contact_id,)).fetchone()

        return {
            "created": existing_id is None,
            "contact": dict(row)
        }



    def save(self, phone, name=None):

        phone = self.normalize_input_phone(phone)

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            result = self._upsert(
                conn,
                phone,
                name
            )

            conn.commit()

            return result

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()


    def get(self, phone):

        raw = str(phone).strip()

        conn = get_connection()

        try:

            contact_id = resolve_contact(
                conn,
                raw
            )

            if contact_id is None:

                phone = self.normalize_phone(raw)

                contact_id = resolve_contact(
                    conn,
                    phone
                )

            if contact_id is None:
                return None

            row = conn.execute("""
                SELECT *
                FROM contacts
                WHERE id = ?
            """, (contact_id,)).fetchone()

            return dict(row) if row else None

        finally:

            conn.close()



    def list(
        self,
        search=None,
        opt_in=None,
        limit=100,
        offset=0
    ):

        conn = get_connection()

        try:

            query = """
                SELECT *
                FROM contacts
                WHERE 1 = 1
            """

            parameters = []


            if search:

                query += """
                    AND (
                        name LIKE ?
                        OR wa_id LIKE ?
                        OR phone LIKE ?
                        OR id IN (
                            SELECT contact_id
                            FROM contact_aliases
                            WHERE alias LIKE ?
                        )
                    )
                """

                parameters.extend([
                    f"%{search}%",
                    f"%{search}%",
                    f"%{search}%",
                    f"%{search}%"
                ])


            if opt_in is not None:

                query += " AND opt_in = ?"

                parameters.append(
                    int(opt_in)
                )

            query += """
                ORDER BY name, wa_id
                LIMIT ? OFFSET ?
            """

            parameters.extend([
                limit,
                offset
            ])

            rows = conn.execute(
                query,
                parameters
            ).fetchall()

            return [dict(row) for row in rows]

        finally:

            conn.close()

    def set_consent(
        self,
        phone,
        authorized,
        source,
        evidence=None
    ):

        phone = self.normalize_phone(phone)

        if not source or not source.strip():

            raise MensageriaError(
                "Informe a origem do consentimento."
            )

        if authorized and not evidence:

            raise MensageriaError(
                "Informe a evidência da autorização."
            )

        timestamp = now()

        action = (
            "opt_in" if authorized
            else "opt_out"
        )

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            result = self._upsert(
                conn,
                phone
            )

            contact_id = result["contact"]["id"]

            if authorized:

                conn.execute("""
                    UPDATE contacts
                    SET
                        opt_in = 1,
                        opt_in_at = ?,
                        updated_at = ?
                    WHERE id = ?
                """, (
                    timestamp,
                    timestamp,
                    contact_id
                ))

            else:

                conn.execute("""
                    UPDATE contacts
                    SET
                        opt_in = 0,
                        opt_out_at = ?,
                        updated_at = ?
                    WHERE id = ?
                """, (
                    timestamp,
                    timestamp,
                    contact_id
                ))

            conn.execute("""
                INSERT INTO contact_consents (
                    contact_id,
                    action,
                    source,
                    evidence,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                contact_id,
                action,
                source,
                evidence,
                timestamp
            ))

            conn.commit()

            return {
                "phone": phone,
                "authorized": authorized,
                "action": action
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def import_csv(self, filename, dry_run=False):

        result = {
            "total": 0,
            "inserted": 0,
            "updated": 0,
            "duplicates": 0,
            "phones_normalized": 0,
            "legacy_mobile_corrected": 0,
            "invalid": 0,
            "errors": [],
            "dry_run": dry_run
        }

        seen = set()

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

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
                        "O CSV precisa ter a coluna telefone."
                    )

                for row in reader:

                    result["total"] += 1

                    try:

                        raw_phone = row.get("telefone")
                        phone, corrected = self.normalize_input_phone_info(raw_phone)
                        result["phones_normalized"] += int(str(raw_phone or "").strip() != phone)
                        result["legacy_mobile_corrected"] += int(corrected)

                        name = (
                            row.get("nome") or ""
                        ).strip()

                    except InvalidPhoneError as exc:

                        result["invalid"] += 1

                        result["errors"].append({
                            "line": reader.line_num,
                            "error": str(exc)
                        })

                        continue

                    if phone in seen:

                        result["duplicates"] += 1
                        continue

                    conn.execute("SAVEPOINT contact_import_row")
                    try:
                        saved = self._upsert(conn, phone, name)
                    except (InvalidPhoneError, MensageriaError) as exc:
                        conn.execute("ROLLBACK TO contact_import_row")
                        conn.execute("RELEASE contact_import_row")
                        result["invalid"] += 1
                        result["errors"].append({
                            "line": reader.line_num,
                            "error": str(exc)
                        })
                        continue
                    conn.execute("RELEASE contact_import_row")
                    seen.add(phone)

                    if saved["created"]:

                        result["inserted"] += 1

                    else:

                        result["updated"] += 1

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

