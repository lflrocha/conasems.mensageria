
import argparse

from conasems.mensageria.services.conflicts import (
    ConflictService
)

from conasems.mensageria.exceptions import (
    MensageriaError
)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "conflict_id",
        type=int
    )

    parser.add_argument(
        "--resolution",
        required=True
    )

    parser.add_argument(
        "--operator",
        required=True
    )

    args = parser.parse_args()

    try:

        result = ConflictService().resolve(
            conflict_id=args.conflict_id,
            resolution=args.resolution,
            resolved_by=args.operator
        )

        print("Conflito:", result["id"])
        print("Status:", result["status"])

    except MensageriaError as exc:

        parser.exit(
            1,
            f"Erro: {exc}\n"
        )


if __name__ == "__main__":
    main()

