import argparse
import json
from conasems.mensageria.storage import get_connection
from conasems.mensageria.services.campaign_collections import migrate_history


def main():
    parser = argparse.ArgumentParser(description="Agrupa as campanhas históricas de Insulinoterapia.")
    parser.add_argument("--operador", required=True)
    parser.add_argument("--confirmar", action="store_true")
    args = parser.parse_args()
    conn = get_connection()
    try:
        result = migrate_history(conn, operator=args.operador, confirm=args.confirmar)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        parser.exit(1, f"Migração não aplicada: {exc}\n")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
