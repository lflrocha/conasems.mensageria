from conasems.mensageria.services.templates import (
    TemplateService
)


def main():

    service = TemplateService()

    result = service.synchronize()

    print()
    print("=" * 60)
    print("CONASEMS MENSAGERIA - SINCRONIZACAO")
    print("=" * 60)

    print("Templates encontrados:", result["total"])
    print("Templates inseridos:", result["inserted"])
    print("Templates atualizados:", result["updated"])
    print("Templates marcados como excluidos:", result["deleted"])

    print("=" * 60)
    print()


if __name__ == "__main__":
    main()
