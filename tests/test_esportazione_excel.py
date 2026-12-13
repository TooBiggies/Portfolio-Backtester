"""Il file scaricabile non deve contenere le serie di prezzo.

Il permesso di testfol.io autorizza l'uso dei dati e la pubblicazione degli output
derivati, non la ridistribuzione. Un export giornaliero dei controvalori per asset
permette di ricostruire il prezzo: fra due ribilanciamenti le quote restano ferme,
quindi il rapporto fra due valori consecutivi è il rapporto fra due prezzi.

Questi test difendono quella regola — dettaglio per asset solo nei giorni di
ribilanciamento, niente `Price_*`/`PMC_*`, niente colonne per asset nel foglio a
tutte le date — e il contratto dei fogli di verifica.
"""

from __future__ import annotations

from io import BytesIO

import pandas as pd
from openpyxl import load_workbook

from esportazione import (
    GIORNI_INTORNO,
    colonne_esportabili,
    date_ribilanciamento,
    righe_da_esportare,
    to_excel_bytes,
    tracciato,
)

FOGLI = {"Legenda", "Tracciato", "Verifiche", "Portfolio", "Riconciliazione"}


def log_finto(giorni: int = 60) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Un log con la stessa forma di quello vero: totali, colonne per asset, prezzi."""
    date = pd.date_range("2020-01-01", periods=giorni, freq="B")
    crescendo = [float(i) for i in range(giorni)]
    dati = {
        "GrossPortfolioValue": [20000.0 + 10 * c for c in crescendo],
        "BrokerPortfolioValue": [18000.0 + 9 * c for c in crescendo],
        "Net": [17000.0 + 8 * c for c in crescendo],
        "Price_VTSIM": [100.0 + c for c in crescendo],
        "PMC_VTSIM": [95.0] * giorni,
        "Gross_VTSIM": [12000.0 + 6 * c for c in crescendo],
        "Gross_GLDSIM": [8000.0 + 4 * c for c in crescendo],
        "Broker_VTSIM": [10800.0 + 5.4 * c for c in crescendo],
        "Broker_GLDSIM": [7200.0 + 3.6 * c for c in crescendo],
        "Net_VTSIM": [10200.0 + 4.8 * c for c in crescendo],
        "Net_GLDSIM": [6800.0 + 3.2 * c for c in crescendo],
        "HoldingCost_VTSIM": [0.02] * giorni,
        "HoldingCost_GLDSIM": [0.01] * giorni,
        "Tax_VTSIM": [0.0] * giorni,
        "Tax_GLDSIM": [0.0] * giorni,
        "TradeCost_VTSIM": [0.0] * giorni,
        "TradeCost_GLDSIM": [0.0] * giorni,
    }
    log = pd.DataFrame(dati, index=date)
    delta = pd.DataFrame({"VTSIM": [0.0] * giorni, "GLDSIM": [0.0] * giorni}, index=date)
    # I ribilanciamenti vanno messi solo se quelle righe esistono: con un log più corto
    # di 31 giorni un iloc[30] solleva IndexError, e il test che usa 20 giorni falliva
    # dentro la fixture invece che sul codice da provare.
    for riga, valore in ((10, 250.0), (30, -120.0)):
        if riga < giorni:
            delta.iloc[riga, 0] = valore
            delta.iloc[riga, 1] = -valore
    return log, delta


def test_le_colonne_dei_prezzi_non_escono():
    log, _ = log_finto()
    colonne = colonne_esportabili(log)
    for vietata in ("Price_", "PMC_", "Broker_", "Net_", "Gross_", "HoldingCost_"):
        assert not [c for c in colonne if c.startswith(vietata)], (
            f"la colonna {vietata}* non deve essere esportabile"
        )
    # i totali restano: sono il risultato della simulazione
    assert "BrokerPortfolioValue" in colonne
    assert "Net" in colonne


def test_le_date_di_ribilanciamento_sono_solo_quelle_con_movimenti():
    _, delta = log_finto()
    date = date_ribilanciamento(delta)
    assert len(date) == 2
    assert all(delta.loc[d].abs().sum() > 0 for d in date)


def test_si_tengono_solo_le_finestre_intorno_ai_ribilanciamenti():
    log, delta = log_finto(giorni=60)
    righe = righe_da_esportare(log, delta)

    # prima e ultima sempre presenti
    assert righe.index[0] == log.index[0]
    assert righe.index[-1] == log.index[-1]
    # due finestre da 5 righe (2 prima, il giorno, 2 dopo) più gli estremi
    attese = 2 * (2 * GIORNI_INTORNO + 1) + 2
    assert len(righe) == attese
    assert len(righe) < len(log) / 2, "il filtro deve ridurre davvero il numero di righe"


def test_il_tracciato_non_ha_una_riga_per_giorno():
    log, delta = log_finto(giorni=60)
    foglio = tracciato(log, delta)

    movimenti = date_ribilanciamento(delta)
    # una riga per ribilanciamento, più la prima e l'ultima data
    assert len(foglio) == len(movimenti) + 2
    assert set(foglio["Data"]) == set(movimenti) | {log.index[0], log.index[-1]}
    assert len(foglio) < len(log)

    colonne_vietate = [c for c in foglio.columns if c.startswith(("Price_", "PMC_"))]
    assert colonne_vietate == []


def test_ogni_asset_ha_valore_prima_dopo_flusso_e_costi():
    log, delta = log_finto()
    foglio = tracciato(log, delta)

    for asset in ("VTSIM", "GLDSIM"):
        for colonna in (f"BrokerAssetValue_{asset}", f"BrokerAssetValueEnd_{asset}",
                        f"Flusso_{asset}", f"TransCost_{asset}", f"Taxes_{asset}",
                        f"RecurCost_{asset}", f"NetAssetValue_{asset}"):
            assert colonna in foglio.columns, colonna

    # valore prima + flusso = valore dopo, su ogni riga
    for asset in ("VTSIM", "GLDSIM"):
        prima = foglio[f"BrokerAssetValue_{asset}"]
        dopo = foglio[f"BrokerAssetValueEnd_{asset}"]
        flusso = foglio[f"Flusso_{asset}"]
        assert (prima + flusso - dopo).abs().max() < 1e-9

    # i costi di detenzione escono col segno dell'uscita, come commissioni e imposte
    assert (foglio["RecurCost_VTSIM"] <= 0).all()


def test_il_file_excel_ha_i_cinque_fogli_e_nessun_prezzo():
    log, delta = log_finto(giorni=60)
    contenuto = to_excel_bytes(log, delta)

    libro = pd.read_excel(BytesIO(contenuto), sheet_name=None)
    assert set(libro) == FOGLI

    portfolio = libro["Portfolio"]
    assert len(portfolio) < len(log)
    assert not [c for c in portfolio.columns if c.startswith(("Price_", "PMC_", "Broker_"))]
    # nel foglio a più date restano i soli totali
    assert set(portfolio.columns) <= {"BrokerPortfolioValue", "NetPortfolioValue",
                                      "GrossPortfolioValue", "Data"}

    # il foglio dei ribilanciamenti contiene solo i giorni con movimenti, più gli estremi
    assert len(libro["Tracciato"]) == 4
    assert len(libro["Verifiche"]) == 2


def test_la_riconciliazione_chiude_e_dichiara_cosa_e_verificabile():
    log, delta = log_finto(giorni=60)

    # uscite note: -6 di commissioni, -4 di imposte, -1.2 di detenzione
    log.loc[log.index[10], "TradeCost_VTSIM"] = -6.0
    log.loc[log.index[30], "Tax_VTSIM"] = -4.0
    log["HoldingCost_VTSIM"] = 0.02       # 60 righe = 1.2
    log["HoldingCost_GLDSIM"] = 0.0

    libro = pd.read_excel(BytesIO(to_excel_bytes(log, delta)), sheet_name="Riconciliazione")
    voce = dict(zip(libro["Voce"], libro["Valore ($)"]))
    lordo = float(log["GrossPortfolioValue"].iloc[-1])
    broker = float(log["BrokerPortfolioValue"].iloc[-1])
    netto = float(log["Net"].iloc[-1])

    assert voce["Valore finale lordo"] == lordo
    assert abs(voce["totale uscite, in dollari dell'epoca"] - (-11.2)) < 1e-9
    # lordo + uscite + mancato rendimento = broker, per costruzione
    assert abs(lordo + voce["totale uscite, in dollari dell'epoca"]
               + voce["mancato rendimento su quelle uscite"] - broker) < 1e-6
    assert abs(voce["totale: valore finale broker"] - broker) < 1e-9
    assert abs(voce["totale: valore finale netto"] - netto) < 1e-9
    # la colonna che dice cosa si può ricontrollare c'è, e qualcosa non lo è
    assert "Verificabile nel file" in libro.columns
    assert libro["Verificabile nel file"].str.startswith("No").any()


def test_nessuna_cella_viene_letta_come_formula():
    log, delta = log_finto(giorni=60)
    libro = load_workbook(BytesIO(to_excel_bytes(log, delta)))
    formule = [(foglio.title, cella.coordinate, cella.value)
               for foglio in libro.worksheets
               for riga in foglio.iter_rows() for cella in riga
               if isinstance(cella.value, str) and cella.value.startswith("=")]
    assert formule == [], f"Excel leggerebbe queste celle come formule: {formule[:3]}"


def test_senza_ribilanciamenti_restano_prima_e_ultima_riga():
    log, delta = log_finto(giorni=20)
    delta[:] = 0.0
    righe = righe_da_esportare(log, delta)
    assert len(righe) == 2
    assert len(tracciato(log, delta)) == 2
