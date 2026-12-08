import argparse

from conasems.mensageria.services.events import (
    process_pending
)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--limit",
        type=int,
        default=100
    )

    args = parser.parse_args()

    result = process_pending(args.limit)

    print("Eventos processados:", result["processed"])
    print("Falhas:", result["failed"])


if __name__ == "__main__":
    main()
