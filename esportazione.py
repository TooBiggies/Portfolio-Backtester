"""Prepara il file Excel scaricabile dall'app.

Il file segue il tracciato di output definito nella discussione #42 dell'organizzazione:
**una riga per giorno e una famiglia di colonne per asset**, con il valore del portafoglio
prima e dopo il ribilanciamento nella stessa riga. Così chi apre il foglio vede, accanto,
quanto valeva ogni asset prima delle operazioni, quanto dopo, quanto è stato spostato e
quanto è costato — senza rifare i conti a mano.

Due vincoli stringono il contenuto.

**1. Le colonne che rivelano i prezzi non escono.** `Price_*` (il prezzo) e `PMC_*` (il
prezzo medio di carico) restano fuori. Anche i controvalori per asset (`Broker_*`, gross,
net) sono pericolosi se messi su **tutte** le date: fra due ribilanciamenti le quote
restano ferme, quindi il rapporto fra due valori consecutivi *è* il rapporto fra due
prezzi, e da lì si ricostruisce l'intera serie giornaliera — ciò che il permesso di
testfol.io vieta di ridistribuire (vedi PERMISSION.md).

**2. Quindi le date con il dettaglio per asset sono solo quelle dei ribilanciamenti**,
più la prima e l'ultima riga. Le finestre di ±2 sedute attorno ai ribilanciamenti restano
nel foglio `Portfolio`, con i soli totali: servono a vedere il contesto, non a rifare la
serie.

I totali di portafoglio (`GrossPortfolioValue`, `BrokerPortfolioValue`, `NetPortfolioValue`)
escono su tutte le righe esportate: sono il risultato della simulazione, non la serie di
mercato.

Fogli:

- `Legenda` — parametri usati, definizioni, convenzioni di segno, avvertenze.
- `Tracciato` — una riga per giorno di ribilanciamento, colonne per asset (il tracciato #42).
- `Verifiche` — per ogni ribilanciamento: valore prima e dopo, flusso netto, costi,
  imposte e gli scarti che devono essere zero.
- `Portfolio` — finestre di ±2 sedute attorno ai ribilanciamenti, solo totali.
- `Riconciliazione` — dal valore lordo al netto: effetto di commissioni, imposte e costi
  di detenzione, con il valore finale che deve coincidere.
"""

from __future__ import annotations

from datetime import datetime
from io import BytesIO

import pandas as pd

# Colonne per asset che contengono direttamente o indirettamente il prezzo.
PREFISSI_RISERVATI = ("Price_", "PMC_")
# Quante sedute prima e dopo un ribilanciamento si tengono nel foglio Portfolio.
GIORNI_INTORNO = 2
# Colonne di portafoglio: il risultato della simulazione, non la serie di mercato.
COLONNE_TOTALI = ("GrossPortfolioValue", "BrokerPortfolioValue", "Net")


# --------------------------------------------------------------------------- #
# Selezione delle righe
# --------------------------------------------------------------------------- #
def colonne_esportabili(df_log: pd.DataFrame) -> list[str]:
    """Le colonne di portafoglio che possono uscire su ogni riga esportata."""
    return [c for c in df_log.columns if c in COLONNE_TOTALI]


def colonne_per_asset(df_log: pd.DataFrame) -> list[str]:
    """Le colonne per asset esportabili (tutte tranne prezzi, PMC e totali)."""
    return [c for c in df_log.columns
            if not c.startswith(PREFISSI_RISERVATI) and c not in COLONNE_TOTALI]


def date_ribilanciamento(df_delta: pd.DataFrame) -> list:
    """Le date in cui almeno un asset è stato comprato o venduto."""
    if df_delta is None or df_delta.empty:
        return []
    movimento = df_delta.fillna(0.0).abs().sum(axis=1)
    return [data for data, totale in movimento.items() if totale > 0]


def righe_da_esportare(df_log: pd.DataFrame, df_delta: pd.DataFrame) -> pd.DataFrame:
    """Le righe del log da tenere: intorno ai ribilanciamenti, più la prima e l'ultima."""
    if df_log.empty:
        return df_log

    posizioni = {0, len(df_log) - 1}
    indice = list(df_log.index)
    posizione_di = {data: i for i, data in enumerate(indice)}

    for data in date_ribilanciamento(df_delta):
        centro = posizione_di.get(data)
        if centro is None:
            continue
        inizio = max(0, centro - GIORNI_INTORNO)
        fine = min(len(indice), centro + GIORNI_INTORNO + 1)
        posizioni.update(range(inizio, fine))

    return df_log.iloc[sorted(posizioni)]


# --------------------------------------------------------------------------- #
# Fogli
# --------------------------------------------------------------------------- #
def _flussi(df_delta: pd.DataFrame) -> pd.DataFrame:
    """I flussi per asset del giorno, con i buchi a zero."""
    if df_delta is None or df_delta.empty:
        return pd.DataFrame()
    return df_delta.fillna(0.0)


def tracciato(df_log: pd.DataFrame, df_delta: pd.DataFrame) -> pd.DataFrame:
    """Il tracciato #42: una riga per giorno di ribilanciamento, colonne per asset.

    Nel log ``Broker_{asset}`` è il controvalore **dopo** le operazioni del giorno,
    quindi il valore prima si ricava sottraendo il flusso negoziato (acquisti positivi).
    """
    if df_log.empty:
        return pd.DataFrame()

    flussi = _flussi(df_delta)
    date_movimento = [d for d in date_ribilanciamento(df_delta) if d in df_log.index]
    date = sorted(set(date_movimento) | {df_log.index[0], df_log.index[-1]})
    righe = df_log.loc[date]
    con_movimento = set(date_movimento)

    def flusso_di(asset: str) -> pd.Series:
        if asset not in flussi.columns:
            return pd.Series(0.0, index=righe.index)
        return flussi[asset].reindex(righe.index).fillna(0.0)

    colonne: dict[str, object] = {
        "Data": list(righe.index),
        "Ribilanciamento": ["Sì" if d in con_movimento else "—" for d in righe.index],
        "GrossPortfolioValue": righe["GrossPortfolioValue"].to_numpy(),
        "BrokerPortfolioValue": righe["BrokerPortfolioValue"].to_numpy(),
        "NetPortfolioValue": righe["Net"].to_numpy(),
    }

    for colonna in colonne_per_asset(df_log):
        asset = colonna.split("_", 1)[1]
        valori = righe[colonna].astype(float).to_numpy()
        if colonna.startswith("Gross_"):
            colonne[f"GrossAssetValue_{asset}"] = valori
        elif colonna.startswith("Broker_"):
            colonne[f"BrokerAssetValue_{asset}"] = valori - flusso_di(asset).to_numpy()
            colonne[f"BrokerAssetValueEnd_{asset}"] = valori
        elif colonna.startswith("Net_"):
            colonne[f"NetAssetValue_{asset}"] = valori
        elif colonna.startswith("TradeCost_"):
            colonne[f"TransCost_{asset}"] = valori
        elif colonna.startswith("Tax_"):
            colonne[f"Taxes_{asset}"] = valori
        elif colonna.startswith("HoldingCost_"):
            # Il motore registra il costo di detenzione positivo: nell'export è un'uscita,
            # quindi negativo come commissioni e imposte.
            colonne[f"RecurCost_{asset}"] = -valori

    for asset in flussi.columns:
        colonne[f"Flusso_{asset}"] = flusso_di(asset).to_numpy()

    return pd.DataFrame(colonne)


def verifiche(df_log: pd.DataFrame, df_delta: pd.DataFrame,
              pesi_target: dict | None = None) -> pd.DataFrame:
    """Un controllo per ogni giorno di ribilanciamento, con gli scarti che devono fare 0."""
    if df_log.empty:
        return pd.DataFrame()

    flussi = _flussi(df_delta)
    colonne_costo = [c for c in df_log.columns if c.startswith("TradeCost_")]
    colonne_imposta = [c for c in df_log.columns if c.startswith("Tax_")]

    righe = []
    for data in date_ribilanciamento(df_delta):
        if data not in df_log.index:
            continue
        flusso = float(flussi.loc[data].sum()) if not flussi.empty else 0.0
        costi = float(df_log.loc[data, colonne_costo].sum()) if colonne_costo else 0.0
        imposte = float(df_log.loc[data, colonne_imposta].sum()) if colonne_imposta else 0.0
        post = float(df_log.loc[data, "BrokerPortfolioValue"])
        pre = post - flusso

        scostamento = None
        if pesi_target:
            broker_post = {a: float(df_log.loc[data, f"Broker_{a}"])
                           for a in pesi_target if f"Broker_{a}" in df_log.columns}
            totale = sum(broker_post.values())
            if totale:
                scostamento = max(abs(broker_post[a] / totale - pesi_target[a])
                                  for a in broker_post) * 100

        righe.append({
            "Data": data,
            "Valore pre ($)": pre,
            "Valore post ($)": post,
            "Variazione ($)": post - pre,
            "Flusso netto ($)": flusso,
            "Commissioni ($)": costi,
            "Imposte ($)": imposte,
            "Scarto di cassa ($)": -flusso + costi + imposte,
            "Scostamento max dal target (punti %)": scostamento,
        })

    return pd.DataFrame(righe)


def riconciliazione(df_log: pd.DataFrame) -> pd.DataFrame:
    """Dal valore lordo al netto, con le uscite effettivamente pagate.

    Le prime righe si ricontrollano sommando le colonne di costo del foglio `Tracciato`.
    Il «mancato rendimento» invece **non è ricavabile dal file**: richiede di rifare la
    simulazione senza costi, perché il capitale risparmiato avrebbe composto a sua volta.
    Qui è dichiarato come quantità a sé, non nascosto dentro un totale.
    """
    if df_log.empty:
        return pd.DataFrame()

    lordo = float(df_log["GrossPortfolioValue"].iloc[-1])
    broker = float(df_log["BrokerPortfolioValue"].iloc[-1])
    netto = float(df_log["Net"].iloc[-1])

    def somma(prefisso: str, segno: float) -> float:
        colonne = [c for c in df_log.columns if c.startswith(prefisso)]
        return segno * float(df_log[colonne].sum().sum()) if colonne else 0.0

    commissioni = somma("TradeCost_", 1.0)      # già negative nel log
    imposte = somma("Tax_", 1.0)                # già negative nel log
    detenzione = somma("HoldingCost_", -1.0)    # il motore le registra positive
    uscite = commissioni + imposte + detenzione
    differenza = broker - lordo
    composto = differenza - uscite
    latente = netto - broker

    righe = [
        {"Voce": "Valore finale lordo", "Valore ($)": lordo,
         "Verificabile nel file": "—",
         "Come si legge": "solo la crescita degli asset: nessun costo, nessuna imposta"},
        {"Voce": "− commissioni di negoziazione pagate", "Valore ($)": commissioni,
         "Verificabile nel file": "Sì: somma delle colonne TransCost del Tracciato",
         "Come si legge": "0,1% per operazione, pagato ai ribilanciamenti"},
        {"Voce": "− imposte pagate ai ribilanciamenti", "Valore ($)": imposte,
         "Verificabile nel file": "Sì: somma delle colonne Taxes del Tracciato",
         "Come si legge": "26% della plusvalenza realizzata vendendo"},
        {"Voce": "− costi di detenzione pagati", "Valore ($)": detenzione,
         "Verificabile nel file": "No: matura ogni giorno, il Tracciato ne mostra solo "
                                  "la quota dei giorni elencati",
         "Come si legge": "TER e bollo, 0,35% all'anno sul valore del portafoglio"},
        {"Voce": "totale uscite, in dollari dell'epoca", "Valore ($)": uscite,
         "Verificabile nel file": "—",
         "Come si legge": "quanto è uscito davvero dal conto, senza rivalutazioni"},
        {"Voce": "mancato rendimento su quelle uscite", "Valore ($)": composto,
         "Verificabile nel file": "No: richiede di rifare la simulazione senza costi",
         "Come si legge": "i soldi pagati nel 1980 non hanno composto fino al 2025"},
        {"Voce": "totale: valore finale broker", "Valore ($)": broker,
         "Verificabile nel file": "Sì: ultima riga di BrokerPortfolioValue",
         "Come si legge": "lordo + uscite + mancato rendimento: deve coincidere"},
        {"Voce": "− imposta latente sulle plusvalenze", "Valore ($)": latente,
         "Verificabile nel file": "—",
         "Come si legge": "26% del guadagno non ancora realizzato: si paga solo vendendo"},
        {"Voce": "totale: valore finale netto", "Valore ($)": netto,
         "Verificabile nel file": "Sì: ultima riga di NetPortfolioValue",
         "Come si legge": "broker + imposta latente: deve coincidere"},
    ]
    return pd.DataFrame(righe)


def legenda(df_log: pd.DataFrame, df_delta: pd.DataFrame,
            parametri: dict | None = None) -> pd.DataFrame:
    """Parametri, definizioni e convenzioni: il foglio da leggere per primo."""
    giorni = len(df_log)
    campione = len(righe_da_esportare(df_log, df_delta))
    righe = [{"Voce": k, "Spiegazione": v} for k, v in (parametri or {}).items()]

    righe += [
        {"Voce": "", "Spiegazione": ""},
        {"Voce": "Cosa contiene questo file", "Spiegazione":
         "Il risultato di una simulazione storica: quanto sarebbe cresciuto il portafoglio, "
         "al netto di commissioni, costi annui e imposte. Non è una previsione."},
        {"Voce": "Foglio Tracciato", "Spiegazione":
         "Una riga per ogni giorno in cui il portafoglio è stato ribilanciato, più la prima e "
         "l'ultima data. Per ogni asset: valore prima delle operazioni (BrokerAssetValue), "
         "valore dopo (BrokerAssetValueEnd), costo di negoziazione (TransCost), imposta "
         "(Taxes), costo di detenzione del giorno (RecurCost) e flusso negoziato (Flusso, "
         "positivo in acquisto)."},
        {"Voce": "Perché non tutte le date", "Spiegazione":
         "Con i valori di ogni giorno e le quote ferme fra un ribilanciamento, il rapporto fra "
         "due righe consecutive darebbe il rapporto fra due prezzi: si potrebbe ricostruire "
         "l'intera serie di mercato, che il permesso di testfol.io vieta di ridistribuire. "
         "Restano quindi le sole date di ribilanciamento, più la prima e l'ultima."},
        {"Voce": "Foglio Portfolio", "Spiegazione":
         "Le date di ribilanciamento con due sedute prima e due dopo, con i soli totali di "
         f"portafoglio: {campione} righe su {giorni} giorni simulati. È un campione, non la "
         "serie completa: non sommare una colonna aspettandoti il totale della simulazione."},
        {"Voce": "Foglio Verifiche", "Spiegazione":
         "Per ogni ribilanciamento: valore prima e dopo, flusso netto, commissioni, imposte. "
         "La colonna «Scarto di cassa» deve valere zero."},
        {"Voce": "Foglio Riconciliazione", "Spiegazione":
         "Dal valore lordo al netto, in cinque passaggi: le uscite effettivamente pagate "
         "(commissioni, imposte, costi di detenzione), il rendimento che quei soldi non hanno "
         "prodotto, il valore broker e l'imposta ancora da pagare. La colonna «Verificabile "
         "nel file» dice quali importi si ricontrollano sommando le colonne del Tracciato e "
         "quali no: i costi di detenzione maturano ogni giorno e il mancato rendimento "
         "richiede di rifare la simulazione, quindi non sono ricavabili dal foglio."},
        {"Voce": "", "Spiegazione": ""},
        {"Voce": "Lordo (Gross)", "Spiegazione":
         "Il portafoglio se non esistessero costi né imposte: solo la crescita degli asset."},
        {"Voce": "Broker", "Spiegazione":
         "Il portafoglio reale: al netto di commissioni, costi annui e imposte pagate ai "
         "ribilanciamenti. È il valore che avresti sul conto."},
        {"Voce": "Netto (Net)", "Spiegazione":
         "Il broker meno l'imposta che pagheresti vendendo tutto l'ultimo giorno: il guadagno "
         "realmente tuo."},
        {"Voce": "", "Spiegazione": ""},
        {"Voce": "Convenzioni di segno", "Spiegazione":
         "Flusso positivo = acquisto, negativo = vendita. TransCost, Taxes e RecurCost sono "
         "negativi: escono dal portafoglio. Le vendite finanziano acquisti, commissioni e "
         "imposte, quindi per ogni data: −flusso + TransCost + Taxes = 0 (colonna «Scarto di "
         "cassa» nel foglio Verifiche)."},
        {"Voce": "Verifica di un ribilanciamento in tre passaggi", "Spiegazione":
         "1) Valore post − valore pre = flusso netto. 2) Il flusso netto meno commissioni e "
         "imposte deve tornare zero: la vendita ha finanziato l'acquisto e i costi. 3) I pesi "
         "dopo il ribilanciamento tornano quelli obiettivo, a meno dell'arrotondamento sulle "
         "quote (colonna «Scostamento max dal target»)."},
    ]
    return pd.DataFrame(righe)


# --------------------------------------------------------------------------- #
# Formattazione
# --------------------------------------------------------------------------- #
def _formatta(workbook) -> None:
    """Larghezze, intestazioni bloccate e formati numerici leggibili."""
    for foglio in workbook.worksheets:
        foglio.freeze_panes = "B2"
        for cella in foglio[1]:
            intestazione = str(cella.value or "")
            foglio.column_dimensions[cella.column_letter].width = max(
                12, min(60, len(intestazione) + 4))
        for riga in foglio.iter_rows(min_row=2):
            for cella in riga:
                valore = cella.value
                if isinstance(valore, datetime):
                    cella.number_format = "dd/mm/yyyy"
                elif isinstance(valore, (int, float)) and not isinstance(valore, bool):
                    cella.number_format = "#,##0.00" if abs(valore) >= 100 else "0.0000"

    primo = workbook["Legenda"]
    primo.freeze_panes = "A2"
    primo.column_dimensions["A"].width = 44
    primo.column_dimensions["B"].width = 110


# --------------------------------------------------------------------------- #
# File
# --------------------------------------------------------------------------- #
def to_excel_bytes(df_log: pd.DataFrame, df_delta: pd.DataFrame,
                   parametri: dict | None = None) -> bytes:
    """Excel del backtest: legenda, tracciato #42, verifiche, contesto e riconciliazione."""
    parametri = parametri if parametri is not None else df_log.attrs.get("parametri")
    pesi_target = df_log.attrs.get("pesi_target")

    colonne = colonne_esportabili(df_log)
    righe = righe_da_esportare(df_log[colonne], df_delta)
    if "Net" in righe.columns:
        righe = righe.rename(columns={"Net": "NetPortfolioValue"})

    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        legenda(df_log, df_delta, parametri).to_excel(writer, sheet_name="Legenda", index=False)
        tracciato(df_log, df_delta).to_excel(writer, sheet_name="Tracciato", index=False)
        verifiche(df_log, df_delta, pesi_target).to_excel(
            writer, sheet_name="Verifiche", index=False)
        righe.rename_axis("Data").to_excel(writer, sheet_name="Portfolio")
        riconciliazione(df_log).to_excel(
            writer, sheet_name="Riconciliazione", index=False)
        _formatta(writer.book)
    return buffer.getvalue()
