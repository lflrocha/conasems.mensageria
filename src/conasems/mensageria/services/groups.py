
from datetime import datetime, timezone

from ..storage import get_connection
from ..exceptions import MensageriaError

from .admin_users import AdminUserService


class GroupService:

    @staticmethod
    def now():

        return datetime.now(
            timezone.utc
        ).isoformat()

    @staticmethod
    def validate(name, description):

        name = (name or "").strip()
        description = (description or "").strip()

        if not name or len(name) > 150:

            raise MensageriaError(
                "O nome deve possuir entre "
                "1 e 150 caracteres."
            )

        if len(description) > 1000:

            raise MensageriaError(
                "Descricao excede 1000 caracteres."
            )

        return name, description

    @staticmethod
    def _get(conn, group_id):

        group = conn.execute("""
            SELECT *
            FROM contact_groups
            WHERE id = ?
        """, (group_id,)).fetchone()

        if not group:

            raise MensageriaError(
                "Grupo nao encontrado."
            )

        return dict(group)

    @staticmethod
    def _audit(
        conn,
        actor,
        action,
        details
    ):

        AdminUserService.audit(
            conn,
            action=action,
            outcome="success",
            user_id=actor["id"],
            username=actor["username"],
            details=details
        )

    def create(
        self,
        name,
        description,
        actor
    ):

        name, description = self.validate(
            name,
            description
        )

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            exists = conn.execute("""
                SELECT id
                FROM contact_groups
                WHERE name = ?
            """, (name,)).fetchone()

            if exists:

                raise MensageriaError(
                    "Ja existe um grupo com esse nome."
                )

            timestamp = self.now()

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

            self._audit(
                conn,
                actor,
                "group.create",
                {
                    "group_id": group_id,
                    "name": name
                }
            )

            conn.commit()

            return group_id

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def update(
        self,
        group_id,
        name,
        description,
        actor
    ):

        name, description = self.validate(
            name,
            description
        )

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            previous = self._get(
                conn,
                group_id
            )

            exists = conn.execute("""
                SELECT id
                FROM contact_groups
                WHERE name = ?
                  AND id != ?
            """, (
                name,
                group_id
            )).fetchone()

            if exists:

                raise MensageriaError(
                    "Ja existe um grupo com esse nome."
                )

            conn.execute("""
                UPDATE contact_groups

                SET name = ?,
                    description = ?,
                    updated_at = ?

                WHERE id = ?

            """, (
                name,
                description,
                self.now(),
                group_id
            ))

            self._audit(
                conn,
                actor,
                "group.update",
                {
                    "group_id": group_id,
                    "previous_name": previous["name"],
                    "name": name
                }
            )

            conn.commit()

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def list(
        self,
        search="",
        limit=25,
        offset=0
    ):

        search = (search or "").strip()[:200]

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            total = conn.execute("""
                SELECT COUNT(*)

                FROM contact_groups

                WHERE name LIKE ?
                   OR description LIKE ?

            """, (
                f"%{search}%",
                f"%{search}%"
            )).fetchone()[0]

            rows = conn.execute("""
                SELECT

                    g.*,

                    COUNT(m.contact_id)
                        AS members,

                    COALESCE(
                        SUM(
                            CASE WHEN c.opt_in = 1
                            THEN 1 ELSE 0 END
                        ), 0
                    ) AS authorized

                FROM contact_groups g

                LEFT JOIN contact_group_members m
                    ON m.group_id = g.id

                LEFT JOIN contacts c
                    ON c.id = m.contact_id

                WHERE g.name LIKE ?
                   OR g.description LIKE ?

                GROUP BY g.id

                ORDER BY g.name COLLATE NOCASE

                LIMIT ? OFFSET ?

            """, (
                f"%{search}%",
                f"%{search}%",
                limit,
                offset
            )).fetchall()

            return {
                "total": total,
                "groups": [
                    dict(row)
                    for row in rows
                ]
            }

        finally:

            conn.rollback()
            conn.close()

    def get(self, group_id):

        conn = get_connection()

        try:

            return self._get(
                conn,
                group_id
            )

        finally:

            conn.close()

    def members(
        self,
        group_id,
        search="",
        limit=25,
        offset=0
    ):

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            self._get(conn, group_id)

            search = f"%{search.strip()[:200]}%"

            base = """
                FROM contact_group_members m

                JOIN contacts c
                    ON c.id = m.contact_id

                WHERE m.group_id = ?

                  AND (
                      c.name LIKE ?
                      OR c.phone LIKE ?
                      OR c.wa_id LIKE ?
                  )
            """

            params = (
                group_id,
                search,
                search,
                search
            )

            total = conn.execute(
                "SELECT COUNT(*) " + base,
                params
            ).fetchone()[0]

            rows = conn.execute(
                """
                SELECT
                    c.*,
                    m.added_by,
                    m.created_at AS membership_at
                """
                + base
                + """
                ORDER BY c.name COLLATE NOCASE, c.id
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset)
            ).fetchall()

            return {
                "total": total,
                "contacts": [
                    dict(row)
                    for row in rows
                ]
            }

        finally:

            conn.rollback()
            conn.close()

    def add_members(
        self,
        group_id,
        contact_ids,
        actor
    ):

        contact_ids = sorted({
            int(item)
            for item in contact_ids
        })

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            self._get(conn, group_id)

            added = 0

            timestamp = self.now()

            for contact_id in contact_ids:

                exists = conn.execute("""
                    SELECT id
                    FROM contacts
                    WHERE id = ?
                """, (contact_id,)).fetchone()

                if not exists:

                    raise MensageriaError(
                        f"Contato {contact_id} inexistente."
                    )

                cursor = conn.execute("""
                    INSERT INTO contact_group_members (

                        group_id,
                        contact_id,
                        added_by,
                        created_at

                    )

                    VALUES (?, ?, ?, ?)

                    ON CONFLICT(group_id, contact_id)
                    DO NOTHING

                """, (
                    group_id,
                    contact_id,
                    actor["username"],
                    timestamp
                ))

                added += cursor.rowcount

            if added:

                self._audit(
                    conn,
                    actor,
                    "group.add_members",
                    {
                        "group_id": group_id,
                        "requested": len(contact_ids),
                        "added": added
                    }
                )

            conn.commit()

            return {
                "requested": len(contact_ids),
                "added": added,
                "existing": len(contact_ids) - added
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def remove_member(
        self,
        group_id,
        contact_id,
        actor
    ):

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            self._get(conn, group_id)

            cursor = conn.execute("""
                DELETE FROM contact_group_members

                WHERE group_id = ?
                  AND contact_id = ?

            """, (
                group_id,
                contact_id
            ))

            if cursor.rowcount:

                self._audit(
                    conn,
                    actor,
                    "group.remove_member",
                    {
                        "group_id": group_id,
                        "contact_id": contact_id
                    }
                )

            conn.commit()

            return bool(cursor.rowcount)

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def delete(self, group_id, actor):

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            group = self._get(
                conn,
                group_id
            )

            total = conn.execute("""
                SELECT COUNT(*)

                FROM contact_group_members

                WHERE group_id = ?

            """, (group_id,)).fetchone()[0]

            conn.execute("""
                DELETE FROM contact_group_members
                WHERE group_id = ?
            """, (group_id,))

            conn.execute("""
                DELETE FROM contact_groups
                WHERE id = ?
            """, (group_id,))

            self._audit(
                conn,
                actor,
                "group.delete",
                {
                    "group_id": group_id,
                    "name": group["name"],
                    "removed_memberships": total
                }
            )

            conn.commit()

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

