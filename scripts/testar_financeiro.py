
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

from fixture_financeiro import financial_test_db

from decimal import Decimal

from conasems.mensageria.storage import (
    get_connection
)

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.finance import (
    FinanceService
)

from conasems.mensageria.services.money import (
    to_micros,
    from_micros
)


def assert_blocked(callback):

    try:

        callback()

    except MensageriaError as exc:

        print("Bloqueio correto:", exc)

    else:

        raise AssertionError(
            "Operacao deveria ter sido bloqueada."
        )


def main():

    print("\nTESTE 1: PRECISAO MONETARIA")

    assert to_micros("0.035") == 35000

    assert to_micros("0,35") == 350000

    assert to_micros("1000") == 1000000000

    assert from_micros(35000) == Decimal("0.035")

    assert (
        30000 * to_micros("0.035")
        == to_micros("1050")
    )

    assert_blocked(
        lambda: to_micros("-1")
    )

    assert_blocked(
        lambda: to_micros("0.0000001")
    )

    assert_blocked(
        lambda: to_micros("NaN")
    )

    with financial_test_db():

        service = FinanceService()

        print("\nTESTE 2: CADASTRO DE TARIFAS")

        service.create_rate(
            category="UTILITY",
            amount="0.035",
            effective_from="2026-12-01",
            source="Tarifa ficticia de teste",
            operator="teste"
        )

        service.create_rate(
            category="UTILITY",
            amount="0.040",
            effective_from="2027-01-01",
            source="Tarifa ficticia futura",
            operator="teste"
        )

        assert len(service.list_rates()) == 2

        print("\nTESTE 3: BLOQUEIO DE TARIFA DUPLICADA")

        assert_blocked(
            lambda: service.create_rate(
                category="UTILITY",
                amount="0.050",
                effective_from="2026-12-01",
                source="Teste duplicidade",
                operator="teste"
            )
        )

        print("\nTESTE 4: VIGENCIA DAS TARIFAS")

        conn = get_connection()

        try:

            current = service.get_rate(
                conn,
                "UTILITY",
                "2026-12-16"
            )

            future = service.get_rate(
                conn,
                "UTILITY",
                "2027-01-01"
            )

            assert current["amount_micros"] == 35000

            assert future["amount_micros"] == 40000

            assert_blocked(
                lambda: service.get_rate(
                    conn,
                    "UTILITY",
                    "2026-11-01"
                )
            )

        finally:

            conn.close()

        print("\nTESTE 5: ESTIMATIVA SEM ORCAMENTO")

        result = service.estimate(
            1,
            "2026-12-16"
        )

        assert result["eligible"] == 1

        assert result["estimated_micros"] == 35000

        assert result["within_budget"] is False

        print(result)

        print("\nTESTE 6: CADASTRO DE ORCAMENTOS")

        service.set_monthly_budget(
            month="2026-12",
            amount="5000",
            operator="teste",
            reason="Orcamento ficticio mensal"
        )

        service.set_campaign_budget(
            campaign_id=1,
            amount="100",
            operator="teste",
            reason="Orcamento ficticio da campanha"
        )

        print("\nTESTE 7: ESTIMATIVA AUTORIZADA")

        result = service.estimate(
            1,
            "2026-12-16"
        )

        assert result["within_budget"] is True

        print(result)

        print("\nTESTE 8: ORCAMENTO INSUFICIENTE")

        service.set_campaign_budget(
            campaign_id=1,
            amount="0.01",
            operator="teste",
            reason="Teste de limite insuficiente"
        )

        result = service.estimate(
            1,
            "2026-12-16"
        )

        assert result["within_budget"] is False

        print(result)

        print("\nTESTE 9: LIMITE MENSAL INSUFICIENTE")

        service.set_campaign_budget(
            campaign_id=1,
            amount="100",
            operator="teste",
            reason="Restauracao do limite"
        )

        service.set_monthly_budget(
            month="2026-12",
            amount="0.01",
            operator="teste",
            reason="Teste de limite mensal"
        )

        result = service.estimate(
            1,
            "2026-12-16"
        )

        assert result["within_budget"] is False

        print("\nTESTE 10: AUDITORIA FINANCEIRA")

        history = service.history()

        assert len(history) == 7

        print("Registros de auditoria:", len(history))

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
