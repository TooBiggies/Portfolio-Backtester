"""Pesi negativi: leva tramite CASHX negativo, con somma netta al 100%.

Criteri di accettazione da docs/SPECIFICA-PESI-NEGATIVI.md. Ogni atteso e' calcolabile
a mano: un solo asset per lato, prezzi costanti, costi a zero dove serve isolare la leva.
"""
import pandas as pd
import pytest

from backtester import backtest
from engine import Portfolio


def scrivi_csv(tmp_path, colonne):
    n = len(next(iter(colonne.values())))
    date = pd.date_range("2020-01-01", periods=n, freq="D")
    df = pd.DataFrame({"Date": [d.strftime("%d/%m/%Y") for d in date], **colonne})
    p = tmp_path / "serie.csv"
    df.to_csv(p, sep=";", index=False)
    return str(p)


def test_leva_con_cashx_negativo_calcola_senza_eccezioni(tmp_path):
    """{A: 1.3, B: -0.3} e' un portafoglio a leva 1,3: deve calcolare."""
    path = scrivi_csv(tmp_path, {"A": [100.0, 100.0], "B": [100.0, 100.0]})
    _, _, s = backtest(1000, {"A": 1.3, "B": -0.3}, data_path=path, brokerage_fee_rate=0.0,
                       annual_costs_rate=0.0, tax_rate=0.0, save_outputs=False)
    # prezzi fermi, costi zero: il valore non cambia
    assert s["final_broker"] == pytest.approx(1000.0, rel=1e-9)


def test_somma_netta_diversa_da_100_resta_un_errore(tmp_path):
    path = scrivi_csv(tmp_path, {"A": [100.0, 100.0], "B": [100.0, 100.0]})
    with pytest.raises(ValueError) as err:
        backtest(1000, {"A": 1.3, "B": -0.2}, data_path=path, brokerage_fee_rate=0.0,
                 annual_costs_rate=0.0, tax_rate=0.0, save_outputs=False)
    assert "somma netta" in str(err.value)


def test_il_riepilogo_espone_lordo_e_leva(tmp_path):
    path = scrivi_csv(tmp_path, {"A": [100.0, 100.0], "B": [100.0, 100.0]})
    _, _, s = backtest(1000, {"A": 1.3, "B": -0.3}, data_path=path, brokerage_fee_rate=0.0,
                       annual_costs_rate=0.0, tax_rate=0.0, save_outputs=False)
    assert s["esposizione_lorda"] == pytest.approx(1.6)
    assert s["leva"] == pytest.approx(1.3)
    assert s["limiti_leva"] is not None  # il costo del margine va dichiarato


def test_senza_leva_i_due_numeri_sono_uno(tmp_path):
    path = scrivi_csv(tmp_path, {"A": [100.0, 100.0]})
    _, _, s = backtest(1000, {"A": 1.0}, data_path=path, brokerage_fee_rate=0.0,
                       annual_costs_rate=0.0, tax_rate=0.0, save_outputs=False)
    assert s["esposizione_lorda"] == pytest.approx(1.0)
    assert s["leva"] == pytest.approx(1.0)
    assert s["limiti_leva"] is None


def test_la_leva_moltiplica_il_rendimento(tmp_path):
    """Con +130%/-30% un +10% dell'asset A produce +13% di capitale, non +10%."""
    path = scrivi_csv(tmp_path, {"A": [100.0, 110.0], "B": [100.0, 100.0]})
    _, _, s = backtest(1000, {"A": 1.3, "B": -0.3}, data_path=path, brokerage_fee_rate=0.0,
                       annual_costs_rate=0.0, tax_rate=0.0, save_outputs=False)
    assert s["final_broker"] == pytest.approx(1130.0, rel=1e-9)


def test_i_costi_di_detenzione_su_una_short_riducono_il_valore(tmp_path):
    """Il costo del prestito titoli deve ridurre il risultato, non aumentarlo.

    Con un fattore unico (1 - ter) la posizione corta si sarebbe ridotta in valore
    assoluto, cioe' il costo sarebbe diventato un guadagno.
    """
    n = 253
    path = scrivi_csv(tmp_path, {"A": [100.0] * n, "B": [100.0] * n})
    _, _, s = backtest(1000, {"A": 1.3, "B": -0.3}, data_path=path, brokerage_fee_rate=0.0,
                       annual_costs_rate=0.02, tax_rate=0.0, save_outputs=False)
    assert s["final_broker"] < 1000.0


def test_la_chiusura_della_short_tassa_l_utile():
    """Short di 10 quote a 100, chiusa a 90: utile 100, imposta 26% = 26."""
    prezzi = pd.Series({"B": 100.0})
    pf, _ = Portfolio.from_weights(prices=prezzi, value=1000, weights={"B": -1.0},
                                brokerage_fee_rate=0.0, annual_costs_rate=0.0, tax_rate=0.26)
    assert pf.holdings["B"] == pytest.approx(-10.0)
    assert pf._pmc("B") == pytest.approx(100.0)

    pf.prices = pd.Series({"B": 90.0})
    fee, tax = pf.cover(90.0, "B", 10.0)
    assert fee == pytest.approx(0.0)
    assert tax == pytest.approx(26.0)
    assert pf.holdings["B"] == pytest.approx(0.0)


def test_vendere_oltre_il_posseduto_su_un_long_resta_un_errore():
    prezzi = pd.Series({"A": 100.0})
    pf, _ = Portfolio.from_weights(prices=prezzi, value=1000, weights={"A": 1.0},
                                brokerage_fee_rate=0.0, annual_costs_rate=0.0, tax_rate=0.26)
    with pytest.raises(ValueError):
        pf.sell(100.0, "A", 20.0)


def test_aumentare_la_short_non_genera_imposta():
    prezzi = pd.Series({"B": 100.0})
    pf, _ = Portfolio.from_weights(prices=prezzi, value=1000, weights={"B": -0.5},
                                brokerage_fee_rate=0.0, annual_costs_rate=0.0, tax_rate=0.26)
    prima = pf.holdings["B"]
    fee, tax = pf.sell(100.0, "B", 1.0)
    assert tax == pytest.approx(0.0)
    assert pf.holdings["B"] == pytest.approx(prima - 1.0)
