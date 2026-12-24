
import json
import getpass
import argparse

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.admin_users import (
    AdminUserService
)


def read_password():

    password = getpass.getpass(
        "Senha: "
    )

    confirmation = getpass.getpass(
        "Confirme a senha: "
    )

    if password != confirmation:

        raise MensageriaError(
            "As senhas nao correspondem."
        )

    return password


def main():

    parser = argparse.ArgumentParser(
        description="Gerenciamento de usuarios"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True
    )

    create = commands.add_parser("criar")

    create.add_argument("username")

    create.add_argument(
        "--nome",
        required=True
    )

    create.add_argument("--email")

    create.add_argument(
        "--perfil",
        choices=[
            "admin",
            "manager",
            "attendant",
            "viewer"
        ],
        default="viewer"
    )

    create.add_argument(
        "--operador",
        required=True
    )

    commands.add_parser("listar")
    commands.add_parser("bloqueios", help="Listar bloqueios temporários ativos")

    unlock = commands.add_parser("desbloquear", help="Limpar bloqueio de autenticação")
    unlock.add_argument("username")
    unlock.add_argument("--operador", required=True)
    unlock.add_argument("--confirmar", action="store_true")


    password = commands.add_parser(
        "alterar-senha"
    )

    password.add_argument(
        "user_id",
        type=int
    )

    password.add_argument(
        "--operador",
        required=True
    )

    args = parser.parse_args()

    service = AdminUserService()

    try:

        if args.command == "criar":

            result = service.create(
                username=args.username,
                name=args.nome,
                email=args.email,
                role="operator" if args.perfil=="attendant" else args.perfil,
                password=read_password(),
                operator=args.operador
            )

        elif args.command == "listar":

            result = service.list()

        elif args.command == "bloqueios":
            result = service.login_locks()

        elif args.command == "desbloquear":
            if not args.confirmar:
                raise MensageriaError("Use --confirmar para efetuar o desbloqueio.")
            result = service.unlock_login(args.username, args.operador)

        elif args.command == "alterar-senha":

            service.change_password(
                user_id=args.user_id,
                password=read_password(),
                operator=args.operador
            )

            result = {
                "status": "password_changed",
                "user_id": args.user_id
            }

        # A chave legada permanece no banco; o CLI exibe o novo perfil.
        for item in result if isinstance(result,list) else [result]:
            if item.get("role")=="operator":
                item["role"]="attendant"
        print(json.dumps(
            result,
            indent=4,
            ensure_ascii=False
        ))

    except MensageriaError as exc:

        parser.exit(
            1,
            f"Erro: {exc}\n"
        )


if __name__ == "__main__":

    main()

