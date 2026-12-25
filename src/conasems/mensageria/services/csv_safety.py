"""CSV de uso administrativo: limitar tamanho e neutralizar fórmulas em texto."""
import csv
import io
import unicodedata


def safe_cell(value):
    if value is None or value == "—":
        return ""
    if not isinstance(value, str):
        return value
    # NFKC somente para detectar prefixos, sem alterar o texto original.
    prefix = unicodedata.normalize("NFKC", value)
    i = 0
    while i < len(prefix) and (
        prefix[i].isspace() or unicodedata.category(prefix[i]) in ("Cc", "Cf")
    ):
        i += 1
    if any(ch in prefix[:i] for ch in "\t\r\n") or prefix[i:].startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def bounded_csv(headers, rows, *, max_rows, max_bytes, delimiter=";"):
    """Não devolve arquivo parcial; contabiliza bytes UTF-8 incluindo BOM."""
    out = io.StringIO(newline="")
    size = 3
    n = 0

    def append(row):
        nonlocal size
        scratch = io.StringIO(newline="")
        csv.writer(scratch, delimiter=delimiter, lineterminator="\r\n").writerow(
            [safe_cell(v) for v in row]
        )
        line = scratch.getvalue()
        size += len(line.encode("utf-8"))
        if size > max_bytes:
            raise ValueError("Exportação acima do limite de tamanho. Reduza o escopo.")
        out.write(line)

    append(headers)
    for row in rows:
        n += 1
        if n > max_rows:
            raise ValueError("Exportação acima do limite de registros. Reduza o escopo.")
        append(row)
    return out.getvalue().encode("utf-8-sig"), n
