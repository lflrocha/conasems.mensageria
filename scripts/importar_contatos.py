
import argparse

from conasems.mensageria.services.contacts import (
    ContactService
)


def main():

    parser = argparse.ArgumentParser(
        description="Importação de contatos"
    )

    parser.add_argument("filename")

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simular importação sem gravar dados"
    )

    args = parser.parse_args()

    service = ContactService()

    result = service.import_csv(
        filename=args.filename,
        dry_run=args.dry_run
    )

    print()
    print("=" * 65)
    print("CONASEMS MENSAGERIA - IMPORTACAO DE CONTATOS")
    print("=" * 65)

    if result["dry_run"]:

        print("MODO SIMULACAO - Nenhum dado sera gravado")
        print()

    labels = {
        "total": "Registros encontrados",
        "inserted": "Novos contatos",
        "updated": "Contatos atualizados",
        "duplicates": "Duplicidades ignoradas",
        "invalid": "Telefones invalidos"
    }

    for key, label in labels.items():

        print(
            f"{label:40} {result[key]:10}"
        )

    if result["errors"]:

        print("\nERROS DE IMPORTACAO")

        for error in result["errors"]:

            print(
                f"Linha {error['line']}: "
                f"{error['error']}"
            )

    print("=" * 65)


if __name__ == "__main__":
    main()

