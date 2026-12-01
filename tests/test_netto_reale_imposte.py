"""Il netto di liquidazione con la deflazione attiva (issue #125).

L'imposta di liquidazione si paga sulla plusvalenza **nominale**, in euro o dollari.
La deflazione serve a misurare il potere d'acquisto del risultato, non a ridurre la
base imponibile: se si deflazionano i prezzi, la plusvalenza tassata diventa quella
reale e il netto di liquidazione risulta sovrastimato.

Il caso di riferimento è quello della issue: 10.000 dollari investiti su un asset che
passa da 100 a 110 mentre l'indice dei prezzi passa da 100 a 110. Nominale: 11.000,
imposta 26% su 1.000 = 260, netto 10.740. Reale: 10.740 / 1,10 = 9.763,64.
"""
from __future__ import annotations

import pytest

from backtester import backtest

PREZZI = """Date;A
02/01/2020;100
03/01/2020;105
06/01/2020;107
07/01/2020;110
"""

CAMBI = """Date;EURUSD;CPI_IT
02/01/2020;1;100
03/01/2020;1;105
06/01/2020;1;107
07/01/2020;1;110
"""


@pytest.fixture()
def percorsi(tmp_path):
    prezzi = tmp_path / "prezzi.csv"
    cambi = tmp_path / "cambi.csv"
    prezzi.write_text(PREZZI, encoding="utf-8")
    cambi.write_text(CAMBI, encoding="utf-8")
    return prezzi, cambi


def esegui(percorsi, reale):
    prezzi, cambi = percorsi
    _, _, summary = backtest(
        initial_value=10_000.0,
        weights={"A": 1.0},
        begin_date="2020-01-02",
        end_date="2020-01-07",
        brokerage_fee_rate=0.0,
        annual_costs_rate=0.0,
        tax_rate=0.26,
        rebalance_threshold=0.05,
        rel_rebalance_threshold=0.2,
        plot=False,
        save_outputs=False,
        valuta="USD",
        reale=reale,
        data_path=str(prezzi),
        data_cambi=str(cambi),
    )
    return summary


def test_imposta_si_paga_sul_nominale(percorsi):
    """Il caso della issue: 9.763,64, non 10.000."""
    summary = esegui(percorsi, reale=True)
    assert summary["final_net"] == pytest.approx(9_763.64, abs=0.01)


def test_senza_deflazione_il_netto_e_quello_di_sempre(percorsi):
    """La correzione non tocca la modalità nominale."""
    summary = esegui(percorsi, reale=False)
    assert summary["final_net"] == pytest.approx(10_740.0, abs=0.01)


def test_il_reale_e_il_nominale_diviso_per_la_sua_inflazione(percorsi):
    """La deflazione non cambia la fiscalità: applica un fattore al risultato."""
    nominale = esegui(percorsi, reale=False)
    reale = esegui(percorsi, reale=True)
    # Indice 100 all'inizio e 110 alla fine della finestra.
    assert reale["final_net"] == pytest.approx(nominale["final_net"] * 100.0 / 110.0, rel=1e-9)
    assert reale["final_broker"] == pytest.approx(nominale["final_broker"] * 100.0 / 110.0, rel=1e-9)
    assert reale["final_gross"] == pytest.approx(nominale["final_gross"] * 100.0 / 110.0, rel=1e-9)


def test_la_passivita_fiscale_resta_quella_nominale(percorsi):
    """L'imposta accantonata è 260 dollari nominali: in potere d'acquisto, 236,36.

    Il motore non registra l'imposta come movimento di cassa: la tiene come passività
    dentro `Net`, giorno per giorno. La prova è quindi la distanza fra il valore del
    portafoglio e il netto, che deflazionata vale 260 × 100/110.
    """
    prezzi, cambi = percorsi
    df_log, _, _ = backtest(
        initial_value=10_000.0,
        weights={"A": 1.0},
        begin_date="2020-01-02",
        end_date="2020-01-07",
        brokerage_fee_rate=0.0,
        annual_costs_rate=0.0,
        tax_rate=0.26,
        rebalance_threshold=0.05,
        rel_rebalance_threshold=0.2,
        plot=False,
        save_outputs=False,
        valuta="USD",
        reale=True,
        data_path=str(prezzi),
        data_cambi=str(cambi),
    )
    imposte_nominali = 0.26 * 1_000.0
    passivita = df_log["BrokerPortfolioValue"].iloc[-1] - df_log["Net"].iloc[-1]
    assert passivita == pytest.approx(imposte_nominali * 100.0 / 110.0, abs=0.02)


def test_il_primo_giorno_non_si_deflaziona(percorsi):
    """Il fattore di deflazione vale 1 sulla prima data: il capitale iniziale non si muove."""
    prezzi, cambi = percorsi
    df_log, _, _ = backtest(
        initial_value=10_000.0,
        weights={"A": 1.0},
        begin_date="2020-01-02",
        end_date="2020-01-07",
        brokerage_fee_rate=0.0,
        annual_costs_rate=0.0,
        tax_rate=0.26,
        rebalance_threshold=0.05,
        rel_rebalance_threshold=0.2,
        plot=False,
        save_outputs=False,
        valuta="USD",
        reale=True,
        data_path=str(prezzi),
        data_cambi=str(cambi),
    )
    assert df_log["BrokerPortfolioValue"].iloc[0] == pytest.approx(10_000.0, abs=1e-6)
    assert df_log["Net"].iloc[0] == pytest.approx(10_000.0, abs=1e-6)
