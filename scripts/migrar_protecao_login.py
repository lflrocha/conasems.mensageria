"""Migração aditiva, preservando o histórico e os bloqueios vigentes."""
import argparse
import json

from conasems.mensageria.storage import get_connection
from conasems.mensageria.services.login_protection import migration_needed, migrate_schema


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirmar", action="store_true")
    args = parser.parse_args()
    conn = get_connection()
    try:
        if args.confirmar:
            conn.execute("BEGIN IMMEDIATE")
            changed = migrate_schema(conn)
            conn.commit()
            print(json.dumps({"modo": "confirmado", "alterada": changed}, ensure_ascii=False))
        else:
            conn.execute("PRAGMA query_only = ON")
            print(json.dumps({"modo": "somente_leitura", "migracao_necessaria": migration_needed(conn)},
                             ensure_ascii=False))
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
