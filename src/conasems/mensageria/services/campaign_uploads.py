
import csv
import hashlib
import os
import re
import secrets
import time

from ..storage import get_db_path
from ..exceptions import MensageriaError


class CampaignUploadService:

    MAX_BYTES = 50 * 1024 * 1024
    MAX_ROWS = 250000
    MAX_COLUMNS = 100
    TTL = 7200

    @classmethod
    def directory(cls):

        directory = (
            get_db_path().parent
            / "campaign_uploads"
        )

        directory.mkdir(
            mode=0o700,
            parents=True,
            exist_ok=True
        )

        return directory

    @classmethod
    def path(cls, token):

        if not re.fullmatch(
            r"[a-f0-9]{64}",
            str(token or "")
        ):

            raise MensageriaError(
                "Identificador de upload invalido."
            )

        return cls.directory() / (token + ".csv")

    @classmethod
    def cleanup(cls):

        cutoff = time.time() - cls.TTL

        for path in cls.directory().glob("*.csv"):

            try:

                if path.stat().st_mtime < cutoff:

                    path.unlink()

            except FileNotFoundError:

                pass

    @classmethod
    def remove(cls, token):

        if token:

            cls.path(token).unlink(
                missing_ok=True
            )

    @classmethod
    def get(cls, token):

        path = cls.path(token)

        try:

            expired = (
                time.time() - path.stat().st_mtime
                > cls.TTL
            )

        except FileNotFoundError:

            raise MensageriaError(
                "Arquivo nao encontrado. "
                "Envie o CSV novamente."
            )

        if expired:

            path.unlink(missing_ok=True)

            raise MensageriaError(
                "Upload expirado. "
                "Envie o CSV novamente."
            )

        return path

    @classmethod
    def fingerprint(cls, path):

        digest = hashlib.sha256()

        with open(path, "rb") as file:

            for chunk in iter(
                lambda: file.read(65536),
                b""
            ):

                digest.update(chunk)

        return digest.hexdigest()

    @classmethod
    def inspect(cls, path):

        try:

            with open(
                path,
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
                    dialect=dialect,
                    strict=True
                )

                fields = reader.fieldnames or []

                if not fields:

                    raise MensageriaError(
                        "CSV sem cabecalho."
                    )

                if len(fields) > cls.MAX_COLUMNS:

                    raise MensageriaError(
                        "CSV possui colunas em excesso."
                    )

                if any(
                    not field
                    or len(field) > 150
                    or field != field.strip()

                    for field in fields
                ):

                    raise MensageriaError(
                        "Cabecalho invalido. Remova "
                        "espacos extras das colunas."
                    )

                if len(set(fields)) != len(fields):

                    raise MensageriaError(
                        "CSV possui colunas duplicadas."
                    )

                if "telefone" not in fields:

                    raise MensageriaError(
                        "O CSV deve possuir a coluna telefone."
                    )

                total = 0
                preview = []

                for row in reader:

                    total += 1

                    if total > cls.MAX_ROWS:

                        raise MensageriaError(
                            "Limite de registros excedido."
                        )

                    if (
                        None in row
                        or any(
                            value is None
                            for value in row.values()
                        )
                    ):

                        raise MensageriaError(
                            f"Linha {reader.line_num}: "
                            "quantidade incorreta de colunas."
                        )

                    if any(
                        "\x00" in value
                        for value in row.values()
                    ):

                        raise MensageriaError(
                            "CSV contem caracteres invalidos."
                        )

                    if len(preview) < 5:

                        preview.append({
                            key: value[:300]
                            for key, value in row.items()
                        })

                if not total:

                    raise MensageriaError(
                        "CSV nao possui registros."
                    )

                return {
                    "fields": fields,
                    "total": total,
                    "preview": preview,
                    "sha256": cls.fingerprint(path)
                }

        except (UnicodeError, csv.Error) as exc:

            raise MensageriaError(
                "CSV invalido. Utilize UTF-8 e "
                "confira o separador das colunas."
            ) from exc

    @classmethod
    def save(cls, uploaded_file):

        filename = uploaded_file.filename or ""

        if not filename.lower().endswith(".csv"):

            raise MensageriaError(
                "Selecione um arquivo CSV."
            )

        cls.cleanup()

        token = secrets.token_hex(32)
        path = cls.path(token)

        try:

            size = 0

            descriptor = os.open(
                path,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL,
                0o600
            )

            with os.fdopen(
                descriptor, "wb"
            ) as file:

                while True:

                    chunk = uploaded_file.stream.read(
                        65536
                    )

                    if not chunk:
                        break

                    size += len(chunk)

                    if size > cls.MAX_BYTES:

                        raise MensageriaError(
                            "Arquivo excede 50 MiB."
                        )

                    file.write(chunk)

            info = cls.inspect(path)

            return {
                "token": token,
                "size": size,
                **info
            }

        except Exception:

            path.unlink(missing_ok=True)
            raise

