import warnings

import matplotlib.pyplot as plt
import pandas as pd

from valuta import carica_serie, converti_prezzi, fattore_deflazione, prima_data_valida

from engine import Portfolio, PortfolioTracker, Rebalancer
from metrics import risk_metrics

# Sotto questa soglia il rendimento annualizzato dipende quasi solo dal punto di partenza:
# un CAGR su tre anni e' il risultato di tre anni, non una stima del rendimento atteso
# (issue #88). Non e' un divieto: la simulazione si esegue, ma il numero va letto sapendolo.
ANNI_MINIMI_AFFIDABILI = 10


def messaggio_orizzonte_breve(years):
    """Avviso quando l'orizzonte e' sotto la soglia di affidabilita', altrimenti None.

    Serve al motore (warning), al riepilogo (chiave `avviso_orizzonte`) e all'interfaccia,
    che lo mostra prima di eseguire: un testo solo, in un posto solo.
    """
    try:
        anni = float(years)
    except (TypeError, ValueError):
        return None
    if anni >= ANNI_MINIMI_AFFIDABILI:
        return None
    return (f"Orizzonte breve: {anni:.1f} anni, sotto la soglia di {ANNI_MINIMI_AFFIDABILI}. "
            f"Il rendimento annualizzato di un periodo cosi' corto dipende quasi solo da dove "
            f"comincia e da dove finisce: i risultati potrebbero non essere affidabili.")

def prepare_price_dataframe(df, begin_date=None, end_date=None, asset_columns=None, date_column='Date'):
    """
    Convert loaded CSV into price DataFrame with Date as index.

    Parameters:
    -----------
    df_raw : pd.DataFrame
        Output from load_data() + preprocess_data()
    asset_columns : list
        Which columns to use as asset prices (exclude Date, etc.)
    date_column : str
        Name of the date column

    Returns:
    --------
    df_prices : pd.DataFrame
        DataFrame with Date as index and assets as columns
    """

    df = df.copy()
    df[date_column] = pd.to_datetime(df[date_column], dayfirst=True, errors="coerce")

    if asset_columns is None:
        asset_columns = [c for c in df.columns if c != date_column]

    # La finestra di default si calcola sulle date GIA' interpretate e sulle sole righe
    # in cui TUTTI gli asset selezionati hanno un prezzo: sul formato gg/mm/aaaa il
    # minimo e il massimo alfabetici non coincidono con quelli cronologici
    # ("31/01/2020" > "01/02/2020"), e una riga con date valida ma prezzi mancanti
    # allargherebbe la finestra oltre i dati realmente disponibili (issue #8: la data
    # iniziale deve essere la meno recente fra quelle in comune a tutti gli asset).
    righe_complete = df.dropna(subset=asset_columns)
    if begin_date is None or end_date is None:
        date_valide = righe_complete[date_column].dropna()
        if date_valide.empty:
            # senza questo, un CSV con date illeggibili restituiva un DataFrame vuoto:
            # indistinguibile da un risultato legittimo.
            raise ValueError(f"Nessuna data valida nella colonna '{date_column}'")
        if begin_date is None:
            begin_date = date_valide.min()
        if end_date is None:
            end_date = date_valide.max()

    df = df[(df[date_column] >= pd.to_datetime(begin_date))].copy()
    df = df[(df[date_column] <= pd.to_datetime(end_date))].copy()
    df = df.reset_index(drop=True)

    # Set Date as index
    df_prices = df.set_index(date_column)[asset_columns]

    return df_prices, begin_date, end_date


def serie_da_dataset(df, colonna, dates, date_column="Date"):
    """Estrae una colonna del dataset allineata alle date della simulazione.

    Serve al tasso privo di rischio (``CASHX``): quella colonna non fa parte del
    portafoglio, quindi non passa da ``prepare_price_dataframe``, ma deve esistere per
    tutte le date simulate. Se manca una data si solleva un errore invece di riempirla
    con zero: un tasso che sparisce per un mese abbasserebbe lo Sharpe senza dirlo.
    """
    nome = colonna.upper()
    if nome not in df.columns:
        disponibili = sorted(c for c in df.columns if c != date_column)
        raise ValueError(f"Colonna {nome!r} assente dal dataset. Disponibili: {disponibili}")
    serie = df.copy()
    serie[date_column] = pd.to_datetime(serie[date_column], dayfirst=True, errors="coerce")
    serie = serie.dropna(subset=[date_column]).set_index(date_column)[nome].astype(float).sort_index()
    mancanti = int(serie.reindex(dates).isna().sum())
    if mancanti:
        raise ValueError(
            f"La colonna {nome!r} non copre la finestra simulata: {mancanti} date senza valore "
            f"(la serie va dal {serie.index.min().date()} al {serie.index.max().date()}).")
    return serie.reindex(dates)


def finestra_simulata(dati, asset_columns, begin_date=None, end_date=None):
    """Prima e ultima data che `backtest()` simulerà davvero, dati gli stessi ingressi.

    E' la regola usata dal motore: si tengono le righe dentro la finestra richiesta, poi
    solo quelle in cui **tutti** gli asset attivi hanno un prezzo (``prepare_price_dataframe``
    piu' il controllo sui NaN). L'interfaccia la chiama per dichiarare l'avviso di orizzonte
    breve *prima* di eseguire: usando la stessa funzione del motore, i due non possono
    avvisare in casi diversi (issue #88).

    Restituisce ``(prima, ultima)`` oppure ``(None, None)`` se non c'e' nessuna riga valida.
    """
    prezzi, _, _ = prepare_price_dataframe(dati, begin_date=begin_date, end_date=end_date,
                                           asset_columns=list(asset_columns))
    if prezzi.empty or prezzi.dropna().empty:
        return None, None
    completi = prezzi.dropna()
    return completi.index[0], completi.index[-1]


def anni_simulati(dati, asset_columns, begin_date=None, end_date=None):
    """Anni della finestra effettivamente simulata, o ``None`` se non calcolabile."""
    prima, ultima = finestra_simulata(dati, asset_columns, begin_date, end_date)
    if prima is None:
        return None
    giorni = (ultima - prima).days
    return giorni / 365.25 if giorni > 0 else None


def _percentuale(valore) -> float | str:
    """Percentuale da scrivere nella legenda.

    Commissioni, costi annui e aliquota possono essere un numero solo o un dizionario
    per asset: nel foglio vanno comunque, altrimenti l'export esplode sui portafogli
    con parametri per asset.
    """
    if isinstance(valore, dict):
        return ", ".join(f"{asset} {float(quota) * 100:.2f}%"
                         for asset, quota in valore.items())
    return float(valore) * 100


def backtest(initial_value, weights, begin_date=None, end_date=None, brokerage_fee_rate=0.,
             rebalance_threshold=0.1, tax_rate=0., annual_costs_rate=0., plot=False,
             save_outputs=True, risk_free_rate: float | str | pd.Series = 0.0, data_path="./Timeseries.csv",
             gov_share=None, bollo_rate=None, rel_rebalance_threshold=None,
             valuta="USD", reale=False, data_cambi=None):
    """
    Performs a backtest of a portfolio over a given time horizon with periodic rebalancing,
    accounting for brokerage fees, taxes, and annual costs.

    Parameters
    ----------
    initial_value : float
        The initial amount of capital invested in the portfolio.

    begin_date : str
        The start date of the backtest in 'YYYY-MM-DD' format.

    end_date : str
        The end date of the backtest in 'YYYY-MM-DD' format.

    weights : dict
        Dictionary of target weights for each asset. Keys are asset names, values are weights
        as decimals (sum should typically equal 1).

    brokerage_fee_rate : float, optional, default=0.0029
        Fractional cost of executing trades (per transaction), applied at rebalancing.

    rebalance_threshold : float, optional, default=0.1
        Maximum deviation from target weights before triggering a rebalance.
        Example: 0.1 triggers a rebalance if an asset weight differs by ±10% from its target.

    rel_rebalance_threshold : float, optional, default=None
        Soglia relativa, frazione del peso obiettivo (0.5 = 50% del peso dell'asset).
        Se valorizzata, il ribilanciamento scatta quando lo scostamento supera la soglia
        assoluta **oppure** quella relativa (OR). Con None si usa la sola soglia assoluta:
        i risultati restano identici a prima.

    tax_rate : float, optional, default=0.26
        Capital gains tax rate applied on realized gains during rebalancing.

    risk_free_rate : float | str | pd.Series, optional, default=0.0
        Tasso privo di rischio per Sharpe e Sortino. Uno scalare annuo (0.02 = 2%),
        una Series di rendimenti giornalieri già allineata alle date, oppure il nome
        di una colonna del dataset (tipicamente ``"CASHX"``): in quest'ultimo caso si
        usa il rendimento giornaliero della colonna, e il tasso varia nel tempo.
        Con 0.0 i due rapporti sono più alti e non confrontabili fra periodi con
        tassi diversi (vedi issue #79).

    valuta : str
        Valuta in cui esprimere il portafoglio: ``"USD"`` (i dati di partenza),
        ``"EUR"``. Convertono i **prezzi**, non il risultato: costi, imposte
        e ribilanciamenti avvengono nella valuta scelta, come per un investitore che
        compra strumenti denominati in euro o in lire.

    reale : bool
        Se vero, i valori sono al netto dell'inflazione italiana: la curva è espressa
        nel potere d'acquisto della prima data simulata.

    data_cambi : str, optional
        Percorso delle serie di cambio e inflazione. Se assente si usa
        ``dati/cambi_inflazione.csv`` accanto a questo modulo.

    Returns
    -------
    None
        - Outputs are saved to Excel files ('output_ptf.xlsx' and 'output_ptf_delta.xlsx') and a PNG plot ('plot.png').
        - Saves a semilogarithmic plot of the compound return over time.
        - Prints summary statistics to the console:
    """

    # --- validazione degli ingressi, prima di leggere i dati ---
    # Pesi che non sommano a 1 non sono un errore innocuo: il ribilanciamento porta il
    # portafoglio ai pesi target vendendo la quota non investita, e il ricavato sparisce
    # (non esiste un conto liquidita'). Il capitale decade verso zero senza alcun errore:
    # con pesi che sommano a 0,5 ogni ribilanciamento dimezza il valore (issue #62).
    if not weights:
        raise ValueError("weights e' vuoto: nessun asset da simulare")
    # Pesi negativi ammessi (leva e copertura): il vincolo e' la somma NETTA a 1.0.
    # L'esposizione lorda puo' superare il 100% - con -30% di CASHX e +130% di azioni
    # il netto e' 100% e la leva e' 1,3. Vedi docs/SPECIFICA-PESI-NEGATIVI.md.
    somma_pesi = sum(float(w or 0.0) for w in weights.values())
    if abs(somma_pesi - 1.0) > 1e-6:
        raise ValueError(
            f"I pesi devono sommare a 1.0 (somma netta, negativi inclusi), "
            f"la somma e' {somma_pesi:.6f}. Pesi ricevuti: {dict(weights)}")

    # Capitale non positivo: con initial_value=0 il ciclo di convergenza del
    # ribilanciamento calcola 0/0 = NaN, e `NaN < 1e-8` e' sempre falso: non termina
    # piu' (issue #66). Con capitale negativo il primo riacquisto non e' finanziabile.
    try:
        capitale = float(initial_value)
    except (TypeError, ValueError):
        raise ValueError(f"Il capitale iniziale deve essere un numero, ricevuto {initial_value!r}")
    if not capitale > 0:      # cattura anche NaN
        raise ValueError(f"Il capitale iniziale deve essere positivo, ricevuto {initial_value!r}")
    # La docstring dichiara begin_date/end_date come str 'YYYY-MM-DD', ma il resto del
    # modulo lavora con Timestamp: normalizziamo qui una volta sola.
    if begin_date is not None and not isinstance(begin_date, pd.Timestamp):
        begin_date = pd.to_datetime(begin_date)
    if end_date is not None and not isinstance(end_date, pd.Timestamp):
        end_date = pd.to_datetime(end_date)

    asset_columns=list(weights.keys())
    dati = pd.read_csv(data_path, sep=";")
    prices, begin_date, end_date = prepare_price_dataframe(dati, begin_date=begin_date, end_date=end_date, asset_columns=asset_columns)
    # Valuta e inflazione si applicano ai PREZZI, non al risultato: così i ribilanciamenti
    # scattano sugli scostamenti in euro e le plusvalenze tassate sono quelle in euro.
    # Il controllo sui buchi della finestra qui sotto legge i prezzi già convertiti, che
    # restano NaN dove erano NaN.
    # Se il portafoglio è espresso in euro o lire, la finestra non può cominciare prima
    # che esistano quelle serie (1971): il dataset dei prezzi parte nel 1969. Si ritaglia
    # qui, invece di far fallire una simulazione che l'utente ha chiesto in buona fede.
    if valuta != "USD":
        inizio_valute = prima_data_valida(data_cambi)
        if prices.index[0] < inizio_valute:
            prices = prices[prices.index >= inizio_valute]
            begin_date = prices.index[0]
    # La valuta si applica ai PREZZI, la deflazione no (issue #125).
    # Il cambio deve entrare nei prezzi, perché i ribilanciamenti scattano sugli scostamenti
    # nella valuta scelta e le plusvalenze tassate sono quelle in quella valuta. L'inflazione
    # invece non deve toccare i prezzi: l'imposta di liquidazione si paga sulla plusvalenza
    # nominale, e deflazionando i prezzi la plusvalenza tassata diventa quella reale — il
    # netto di liquidazione risulta così sovrastimato (sul caso della issue: 10.000 invece
    # di 9.763,64). La deflazione si applica alle serie di valore, dopo la simulazione.
    prices = converti_prezzi(prices, valuta=valuta, reale=False, percorso=data_cambi)
    # Ogni asset con peso > 0 deve avere un prezzo per tutta la finestra richiesta.
    # Un NaN (asset che parte dopo, o che finisce prima) rende il valore di
    # portafoglio non finito: storicamente il risultato era "capitale finale 0.00".
    assets_attivi = [c for c in asset_columns if float(weights.get(c, 0.0) or 0.0) > 0.0]
    incompleti = [c for c in assets_attivi if prices[c].isna().any()]
    if incompleti:
        dettagli = []
        for c in incompleti:
            validi = prices[c].dropna().index
            dettagli.append(f"{c}: nessun prezzo nella finestra" if len(validi) == 0
                            else f"{c}: prezzi solo dal {validi[0].date()} al {validi[-1].date()}")
        raise ValueError(
            "Finestra temporale non coperta da tutti gli asset selezionati "
            f"(richiesta {prices.index[0].date()} / {prices.index[-1].date()}): "
            + "; ".join(dettagli)
            + ". Restringere la data iniziale o finale all'intervallo comune."
        )

    # Finestra vuota: date tutte fuori dal dataset, solo giorni non di borsa, oppure data
    # iniziale successiva alla finale. Prima usciva `IndexError: single positional indexer
    # is out-of-bounds` da `prices.iloc[0]` — un messaggio che non dice niente a chi usa
    # l'app, che mostra i ValueError e non gli IndexError.
    if prices.empty:
        date_valide = pd.to_datetime(dati["Date"], dayfirst=True, errors="coerce").dropna()
        dal = date_valide.min().date() if len(date_valide) else "n.d."
        al = date_valide.max().date() if len(date_valide) else "n.d."
        raise ValueError(
            "Nessun giorno di borsa nella finestra richiesta "
            f"({pd.to_datetime(begin_date).date()} / {pd.to_datetime(end_date).date()}): "
            "le date sono invertite, oppure cadono tutte fuori dai dati. "
            f"Il dataset copre dal {dal} al {al}."
        )

    dates = prices.index
    initial_prices = prices.iloc[0]

    # Tasso privo di rischio: uno scalare annuo (comportamento storico) oppure il nome di
    # una colonna del dataset, tipicamente "CASHX" (cash 3 mesi). Nel secondo caso si usa
    # il rendimento giornaliero della colonna, quindi il tasso varia nel tempo come varia
    # il mercato monetario: con rf=0 lo Sharpe degli ultimi anni era sovrastimato.
    if isinstance(risk_free_rate, str):
        origine_rf = risk_free_rate.upper()
        prezzi_rf = serie_da_dataset(dati, origine_rf, dates)
        serie_rf = prezzi_rf.pct_change().fillna(0.0)
    else:
        origine_rf = "costante" if risk_free_rate else "0"
        serie_rf = risk_free_rate

    # Initialize tracker
    tracker = PortfolioTracker(asset_columns=asset_columns, begin_date=begin_date)

    # Ideal portfolio (zero costs) — its "broker" will be labeled as "gross" in output.
    # gov_share NON va passato: tax_rate_for() vale (1-quota)*tax_rate + quota*gov_rate, quindi
    # con tax_rate=0 il solo gov_share farebbe pagare il 12,5% sui titoli di Stato anche nel
    # portafoglio a costi zero, e il "lordo" smetterebbe di essere lordo (37.388,49 senza quota
    # contro 36.688,50 con i Treasury al 100%: 700 USD di imposte nascoste nel benchmark).
    # Il portafoglio ideale non ha parametri fiscali.
    #
    # Nota: annual_costs_rate=0 qui azzera TUTTI i costi di detenzione (bollo compreso, che
    # dal #73 non e' piu' un parametro separato), quindi il "lordo" resta a costo zero senza
    # dover neutralizzare altro.
    ideal_pf, _ = Portfolio.from_weights(
        prices=initial_prices, value=initial_value,
        weights=weights, brokerage_fee_rate=0., annual_costs_rate=0., tax_rate=0., gov_share=None)
    ideal_rebalancer = Rebalancer(
        target_weights=pd.Series(weights), threshold=rebalance_threshold, tax_rate=0.,
        rel_threshold=rel_rebalance_threshold)

    # Real portfolio
    real_pf, fees = Portfolio.from_weights(
        prices=initial_prices, value=initial_value,
        weights=weights, brokerage_fee_rate=brokerage_fee_rate,
        annual_costs_rate=annual_costs_rate, tax_rate=tax_rate, gov_share=gov_share,
        bollo_rate=bollo_rate)
    real_rebalancer = Rebalancer(
        target_weights=pd.Series(weights), threshold=rebalance_threshold, tax_rate=tax_rate,
        rel_threshold=rel_rebalance_threshold)

    # Registra lo stato iniziale (t=0)
    tracker.update(real_pf, dates[0], gross_portfolio=ideal_pf,
        taxes=pd.Series(0., index=real_pf.prices.index), costs=fees,
        trade_deltas={col: 0. for col in asset_columns})

    for i in range(1, len(dates)):
        # 1. Aggiorna i prezzi
        real_pf.prices = prices.iloc[i]
        ideal_pf.prices = prices.iloc[i]

        # 2. Costi di detenzione giornalieri (si compongono; nulli per l'ideale senza costi)
        real_pf.apply_holding_costs()
        ideal_pf.apply_holding_costs()

        # 3. Controlla ed esegue il ribilanciamento
        costs, taxes, trade_deltas = real_rebalancer.rebalance(real_pf)
        ideal_rebalancer.rebalance(ideal_pf)

        # 4. Registra lo stato
        tracker.update(real_pf, dates[i], gross_portfolio=ideal_pf,
            taxes=taxes, costs=costs, trade_deltas=trade_deltas)

    df_log, df_log_delta = tracker.to_dataframes()

    # Deflazione applicata ai VALORI, ora che imposte e costi sono stati calcolati sul
    # nominale (issue #125). Tutte le colonne monetarie vengono riportate al potere
    # d'acquisto della prima data della finestra; i prezzi e i prezzi medi di carico
    # restano nominali, perché sono la memoria di cosa è stato pagato davvero.
    if reale:
        fattore_reale = fattore_deflazione(dates, carica_serie(data_cambi))
        monetarie = [c for c in df_log.columns
                     if not c.startswith(("Price_", "PMC_"))]
        df_log[monetarie] = df_log[monetarie].mul(fattore_reale, axis=0)
        df_log_delta = df_log_delta.mul(fattore_reale, axis=0)

    # Metriche di rischio (issue #17, #18) sulle tre serie, con le stesse convenzioni
    # dichiarate in metrics.py. Un valore non calcolabile resta None.
    serie = {"broker": "BrokerPortfolioValue", "net": "Net"}
    if "GrossPortfolioValue" in df_log.columns:
        serie["gross"] = "GrossPortfolioValue"
    risk = {nome: risk_metrics(df_log[col], risk_free_rate=serie_rf)
            for nome, col in serie.items()}

    if save_outputs:
        df_log.to_excel("output_ptf.xlsx")
        df_log_delta.to_excel("output_ptf_delta.xlsx")
        df_log.to_csv("output_ptf.csv")
        df_log_delta.to_csv("output_ptf_delta.csv")

    # Gli anni vanno calcolati sullo span effettivamente simulato: se la serie
    # parte dopo la data richiesta (o finisce prima), usare le date richieste
    # sottostima o sovrastima il CAGR. L'arrotondamento va fatto DOPO la divisione:
    # arrotondare prima manda in ZeroDivisionError ogni finestra sotto ~4 giorni.
    giorni = (dates[-1] - dates[0]).days
    if giorni <= 0:
        raise ValueError("La finestra di simulazione deve coprire almeno un giorno")
    # Nessun arrotondamento: `years` e' un **esponente** (compound_factor ** (1/years)), e
    # su finestre corte l'arrotondamento a due decimali domina il risultato. Su 5 giorni di
    # borsa 0,0164 diventava 0,02 e il CAGR passava da 32.996% a 11.639% (issue #88).
    # L'arrotondamento resta solo dove si stampa.
    years = giorni / 365.25
    avviso_orizzonte = messaggio_orizzonte_breve(years)
    if avviso_orizzonte:
        warnings.warn(avviso_orizzonte, UserWarning, stacklevel=2)

    # Con la deflazione attiva il tracker lavora sul nominale: i numeri da mostrare, da
    # mettere nel summary e da disegnare sono quelli delle serie deflazionate (issue #125).
    # Senza deflazione restano le fonti storiche, così i valori di sempre non si muovono.
    def _fattore_composto(colonna, nome_fattore):
        if reale:
            return df_log[colonna].iloc[-1] / df_log[colonna].iloc[0]
        return tracker.compound_factor[nome_fattore]

    def _serie_composta(colonna, nome_fattore):
        if reale:
            return df_log[colonna] / df_log[colonna].iloc[0]
        return tracker.compound_return[nome_fattore]

    def _finale(colonna, nominale):
        return df_log[colonna].iloc[-1] if reale else nominale

    cagr_gross = _fattore_composto("GrossPortfolioValue", "gross_assets_value") ** (1 / years) - 1
    cagr_broker = _fattore_composto("BrokerPortfolioValue", "broker_assets_value") ** (1 / years) - 1
    cagr_net = _fattore_composto("Net", "net_assets_value") ** (1 / years) - 1
    finale_gross = _finale("GrossPortfolioValue", ideal_pf.broker_assets_value)
    finale_broker = _finale("BrokerPortfolioValue", real_pf.broker_assets_value)
    finale_net = _finale("Net", real_pf.net_assets_value)

    print(f"Orizzonte temporale   {dates[0].date()} / {dates[-1].date()}")
    print(
        f"Anni in simulazione   {years:.2f}"
    )
    print(f"CAGR  (gross)    {cagr_gross * 100:.2f}%")
    print(f"CAGR  (broker)   {cagr_broker * 100:.2f}%")
    print(f"CAGR  (net)      {cagr_net * 100:.2f}%")

    print(f"Total compound return (gross)  {_fattore_composto('GrossPortfolioValue', 'gross_assets_value') * 100:.2f}%")
    print(f"Total compound return (broker) {_fattore_composto('BrokerPortfolioValue', 'broker_assets_value') * 100:.2f}%")
    print(f"Total compound return (net)    {_fattore_composto('Net', 'net_assets_value') * 100:.2f}%")

    print(f"Capitale iniziale {initial_value}")
    print(f"Valore finale gross {finale_gross:.2f}")
    print(f"Capitale finale {finale_broker:.2f}")
    print(f"Capitale finale liquido {finale_net:.2f}")

    m = risk["net"]
    def _p(x): return "n.d." if x is None else f"{x * 100:.2f}%"
    def _r(x): return "n.d." if x is None else f"{x:.2f}"
    print(f"Volatilità annua (netta)  {_p(m['volatility'])}")
    print(f"Max drawdown (netto)      {_p(m['max_drawdown'])}")
    if m["peak_date"] is not None:
        print(f"  da {m['peak_date'].date()} a {m['trough_date'].date()}  ({m['amount']:.2f} USD)")
    _rf_medio = m.get("risk_free_mean") or 0.0
    print(f"Sharpe  (netto, rf {origine_rf} {_rf_medio * 100:.2f}%)  {_r(m['sharpe'])}")
    print(f"Sortino (netto)           {_r(m['sortino'])}")
    print(f"Ulcer index (netto)       {_p(m['ulcer_index'])}")
    print(f"Calmar (netto)            {_r(m['calmar'])}")

    # La figura si crea solo se serve: con plot=False e save_outputs=False il grafico
    # non lo vede nessuno, e crearlo dentro un thread che non e' il main (Streamlit,
    # AppTest) con un backend interattivo fa terminare il processo.
    if plot or save_outputs:
        plt.semilogy(df_log.index, _serie_composta('GrossPortfolioValue', 'gross_assets_value'), label='gross')
        plt.semilogy(df_log.index, _serie_composta('BrokerPortfolioValue', 'broker_assets_value'), label='broker')
        plt.semilogy(df_log.index, _serie_composta('Net', 'net_assets_value'), label='net')
        plt.xlabel("Data")
        plt.ylabel("Compound Return %")
        plt.legend()
        plt.grid(True)
        plt.tight_layout()
        if save_outputs:
            plt.savefig("plot.png")
        if plot:
            plt.show()
    else:
        plt.close()

    # Lordo e leva dai pesi, non dal valore finale: sono proprieta' della strategia.
    _assoluti = sum(abs(float(w or 0.0)) for w in weights.values())
    _lunghi = sum(float(w or 0.0) for w in weights.values() if float(w or 0.0) > 0.0)
    esposizione_lorda = _assoluti
    leva = _lunghi if _lunghi > 0 else 0.0

    summary = {
        "begin_date": dates[0],
        "end_date": dates[-1],
        "years": years,
        # Valuta e deflazione con cui sono espressi i valori: senza questi due campi
        # l'interfaccia non saprebbe se scrivere "$", "€" o "₤" accanto a un numero.
        "valuta": valuta,
        "reale": bool(reale),
        # Orizzonte breve: la simulazione si esegue lo stesso, ma chi legge il numero
        # deve sapere che sotto i dieci anni il CAGR e' poco informativo (issue #88).
        "orizzonte_breve": avviso_orizzonte is not None,
        "avviso_orizzonte": avviso_orizzonte,
        "cagr_gross": cagr_gross,
        "cagr_broker": cagr_broker,
        "cagr_net": cagr_net,
        "final_gross": finale_gross,
        "final_broker": finale_broker,
        "final_net": finale_net,
        "risk_metrics": risk,
        # Tasso effettivamente usato, annualizzato: con uno scalare e' lo scalare stesso
        # (come prima), con una serie e' la sua media. E' il numero che finisce
        # nell'intestazione della tabella, quindi deve essere un float in ogni caso.
        "risk_free_rate": float((risk["net"] or {}).get("risk_free_mean") or 0.0),
        "risk_free_rate_source": origine_rf,
        # Esposizione lorda e leva rispondono a due domande diverse: quanto e' grande il
        # portafoglio (somma dei valori assoluti) e quanto e' indebitato (attivita' su
        # capitale proprio). Con pesi tutti positivi valgono 1,0 entrambe.
        "esposizione_lorda": esposizione_lorda,
        "leva": leva,
        # Limiti dichiarati: il motore non addebita un interesse di finanziamento sul debito
        # implicito creato dalle posizioni corte, e non compensa le minusvalenze.
        "limiti_leva": (None if leva <= 1.0 + 1e-9 else
                        "Il costo del finanziamento della leva non e' addebitato: i pesi "
                        "negativi finanziano i long al tasso zero. Le minusvalenze non "
                        "sono compensate."),
    }

    # Materiale per l'export Excel: i parametri effettivamente usati, così il foglio
    # Legenda si documenta da solo (capitale, soglie, costi, aliquota) senza cambiarne
    # la firma, che continua a restituire una tupla a tre.
    df_log.attrs["parametri"] = {
        "Capitale iniziale": float(initial_value),
        "Data inizio": str(dates[0].date()),
        "Data fine": str(dates[-1].date()),
        "Valuta": str(valuta),
        "Valori": "reali (potere d'acquisto della prima data)" if reale else "nominali",
        "Portafoglio": ", ".join(f"{asset} {peso * 100:.0f}%" for asset, peso in weights.items()),
        "Soglia di ribilanciamento (punti di peso %)": float(rebalance_threshold) * 100,
        "Soglia relativa (% del peso obiettivo)": (None if rel_rebalance_threshold is None
                                                   else float(rel_rebalance_threshold) * 100),
        "Commissione per operazione (%)": _percentuale(brokerage_fee_rate),
        "Costo annuo di detenzione (%)": _percentuale(annual_costs_rate),
        "Aliquota sulle plusvalenze (%)": _percentuale(tax_rate),
    }
    df_log.attrs["pesi_target"] = {str(a): float(w) for a, w in weights.items()}
    return df_log, df_log_delta, summary


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Backtest da riga di comando. Senza argomenti esegue la simulazione "
                    "di esempio in dollari.")
    parser.add_argument("--valuta", choices=["USD", "EUR"], default="USD",
                        help="Valuta dei valori: USD (dati di partenza) o EUR (ante-1999 ricostruito dalla lira). "
                             "Il cambio è applicato ai prezzi, non al risultato.")
    parser.add_argument("--reale", action="store_true",
                        help="Valori al netto dell'inflazione italiana (potere d'acquisto "
                             "della prima data simulata).")
    argomenti = parser.parse_args()

    weights = {
        'VTSIM': 0.60,
        'SPYSIM': 0.00,
        'VXUSSIM': 0.00,
        'GLDSIM': 0.10,
        'CASHX': 0.00,  # Cash as liquidity
        'SHYSIM': 0.00,
        'IEFSIM': 0.00,
        'TLTSIM': 0.00,
        'ZROZSIM': 0.25,
        'KMLMSIM': 0.00,
        'DBMFSIM': 0.05,
    }

    backtest(
        initial_value=10000,
        weights=weights,
        begin_date=pd.to_datetime("2010-01-02"),
        end_date=pd.to_datetime("2025-09-01"),
        brokerage_fee_rate=0.0029,
        rebalance_threshold=0.1,
        tax_rate=0.26,
        # Lo stesso tasso dell'app (issue #79): con rf=0 questo entry point
        # stampava uno Sharpe più alto di quello mostrato dall'interfaccia
        # sulla stessa simulazione.
        risk_free_rate="CASHX",
        valuta=argomenti.valuta,
        reale=argomenti.reale,
    )
