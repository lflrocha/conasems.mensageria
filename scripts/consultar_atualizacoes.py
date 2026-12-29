#!/usr/bin/env python3
"""Consulta versões e publica o resultado. Não instala pacotes."""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from conasems.mensageria.services import package_updates as updates, updates_requests


def failed(data):
    return (any(s["state"] == "error" for s in data["sources"].values())
            or any(a["state"] == "error" for a in data["audits"].values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("acao", choices=("verificar", "status"))
    parser.add_argument("--confirmar", action="store_true", help="Publica no diretório privado do serviço.")
    args = parser.parse_args()
    if args.acao == "status":
        if args.confirmar:
            parser.error("--confirmar aplica-se somente a verificar")
        data = updates.snapshot()
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0 if data["state"] == "ok" else 1
    if os.geteuid() == 0:
        parser.error("Execute como usuário mensageria, não root.")
    if args.confirmar:
        data = updates_requests.execute(updates.collect, updates.publish, failed)
    else:
        data = updates.collect()
    print(json.dumps({
        "publicado": args.confirmar, "consultado_em": updates.iso(data["checked_at"]),
        "auditorias": {key: {"estado": a["state"], "verificadas": a["checked"], "vulnerabilidades": len(a["findings"]), "nao_avaliadas": len(a["skipped"]), "erro": updates.ERRORS.get(a["error"])} for key, a in data["audits"].items()},
        "fontes": {key: {"estado": source["state"],
                         "atualizacoes": len(source["rows"]) if source["state"] == "ok" else None,
                         "erro": updates.ERRORS.get(source["error"])}
                   for key, source in data["sources"].items()},
    }, ensure_ascii=False, indent=2))
    return int(failed(data))


if __name__ == "__main__":
    raise SystemExit(main())
