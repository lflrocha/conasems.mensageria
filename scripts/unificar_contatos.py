
import argparse

from conasems.mensageria.storage import get_connection

from conasems.mensageria.services.identity import (
    register_alias,
    now,
)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("principal", type=int)
    parser.add_argument("duplicado", type=int)
    parser.add_argument("--phone", required=True)
    parser.add_argument("--wa-id", required=True)
    parser.add_argument("--apply", action="store_true")

    args = parser.parse_args()

    if args.principal == args.duplicado:
        parser.error("Os contatos precisam ser diferentes.")

    conn = get_connection()

    try:

        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")

        principal = conn.execute("""
            SELECT *
            FROM contacts
            WHERE id = ?
        """, (args.principal,)).fetchone()

        duplicado = conn.execute("""
            SELECT *
            FROM contacts
            WHERE id = ?
        """, (args.duplicado,)).fetchone()

        if not principal or not duplicado:
            raise ValueError("Contato nao encontrado.")

        print("Contato principal:")
        print(dict(principal))

        print("\nContato duplicado:")
        print(dict(duplicado))

        ids = (
            args.principal,
            args.duplicado
        )

        aliases = {
            args.phone,
            args.wa_id,
            principal["wa_id"],
            principal["phone"],
            duplicado["wa_id"],
            duplicado["phone"],
        }

        rows = conn.execute("""
            SELECT alias
            FROM contact_aliases
            WHERE contact_id IN (?, ?)
        """, ids).fetchall()

        aliases.update(row["alias"] for row in rows)

        aliases.discard(None)
        aliases.discard("")

        # Verifica conflitos com outros contatos.

        for alias in aliases:

            conflict = conn.execute("""
                SELECT id
                FROM contacts
                WHERE (wa_id = ? OR phone = ?)
                  AND id NOT IN (?, ?)

                UNION

                SELECT contact_id
                FROM contact_aliases
                WHERE alias = ?
                  AND contact_id NOT IN (?, ?)
            """, (
                alias,
                alias,
                *ids,
                alias,
                *ids
            )).fetchone()

            if conflict:
                raise ValueError(
                    f"Alias em conflito: {alias}"
                )

        # Recupera o consentimento mais recente.

        consent = conn.execute("""
            SELECT *
            FROM contact_consents
            WHERE contact_id IN (?, ?)
            ORDER BY created_at DESC, id DESC
            LIMIT 1
        """, ids).fetchone()

        opt_in = int(
            consent is not None
            and consent["action"] == "opt_in"
        )

        opt_in_at = conn.execute("""
            SELECT MAX(created_at)
            FROM contact_consents
            WHERE contact_id IN (?, ?)
              AND action = 'opt_in'
        """, ids).fetchone()[0]

        opt_out_at = conn.execute("""
            SELECT MAX(created_at)
            FROM contact_consents
            WHERE contact_id IN (?, ?)
              AND action = 'opt_out'
        """, ids).fetchone()[0]

        campaign_recipient = conn.execute("""
            SELECT id
            FROM campaign_recipients
            WHERE contact_id IN (?, ?)
            LIMIT 1
        """, ids).fetchone()

        if campaign_recipient:

            raise ValueError(
                "Unificacao bloqueada: um dos contatos "
                "possui vinculo com campanhas. "
                "Analise os destinatarios antes de unificar."
            )



        # Transfere as mensagens.

        messages = conn.execute("""
            UPDATE messages
            SET contact_id = ?
            WHERE contact_id = ?
        """, ids).rowcount

        # Transfere o historico de consentimentos.

        consents = conn.execute("""
            UPDATE contact_consents
            SET contact_id = ?
            WHERE contact_id = ?
        """, ids).rowcount

        # Transfere os aliases.

        conn.execute("""
            UPDATE contact_aliases
            SET contact_id = ?
            WHERE contact_id = ?
        """, ids)

        # Remove o registro duplicado.

        conn.execute("""
            DELETE FROM contacts
            WHERE id = ?
        """, (args.duplicado,))

        # Atualiza o contato principal.

        conn.execute("""
            UPDATE contacts
            SET
                phone = ?,
                wa_id = ?,
                name = ?,
                opt_in = ?,
                opt_in_at = ?,
                opt_out_at = ?,
                updated_at = ?
            WHERE id = ?
        """, (
            args.phone,
            args.wa_id,
            principal["name"] or duplicado["name"],
            opt_in,
            opt_in_at,
            opt_out_at,
            now(),
            args.principal
        ))

        for alias in aliases:

            register_alias(
                conn,
                args.principal,
                alias,
                source="manual_merge"
            )

        print("\nResultado da unificacao:")
        print("Contato mantido:", args.principal)
        print("Contato removido:", args.duplicado)
        print("Mensagens transferidas:", messages)
        print("Consentimentos transferidos:", consents)
        print("Opt-in resultante:", opt_in)
        print("Aliases:", sorted(aliases))

        if args.apply:

            conn.commit()

            print("\nUnificacao realizada.")

        else:

            conn.rollback()

            print(
                "\nSIMULACAO: nenhuma alteracao gravada."
            )

    except Exception:

        conn.rollback()
        raise

    finally:

        conn.close()


if __name__ == "__main__":
    main()

