import warnings

import pandas as pd
import numpy as np

from contextlib import contextmanager


def per_asset(value, index, default: float = 0.0) -> pd.Series:
    """Normalizza un parametro in una Series per asset.

    Accetta uno scalare (replicato su tutti gli asset), un dict {asset: valore}
    o una Series gia' allineata. E' il punto in cui i tre tipi di costo
    diventano parametri per strumento senza cambiare il resto del motore:
    assente significa `default`.
    """
    if value is None:
        return pd.Series(default, index=index, dtype='float64')
    if isinstance(value, pd.Series):
        return value.reindex(index).fillna(default).astype('float64')
    if isinstance(value, dict):
        return pd.Series({asset: float(value.get(asset, default)) for asset in index}, dtype='float64')
    return pd.Series(float(value), index=index, dtype='float64')


class Portfolio:
    def __init__(self, prices: pd.Series, initial_value: float = 1., brokerage_fee_rate=None, ter: pd.Series = None,
                 tax_rate: float = 0.26, bollo_rate: float = None,
                 gov_share: dict = None, gov_rate: float = 0.125):
        """
        Initializes a Portfolio instance with price data and financial settings.

        Args:
            prices (pd.Series): A pandas Series containing asset prices indexed by time.
            initial_value (float): The starting capital amount of the portfolio. Defaults to 1.
            brokerage_fee_rate: commissione per transazione. Scalare, dict {asset: tasso}
                o Series per asset. 0.001 = 0,1%.
            ter (pd.Series): costi annui di detenzione per asset (gia' divisi per 252).

        Attributes:
            prices: The source of asset prices.
            holdings: Current quantity of assets held.
            assets_costs: Cost basis for each asset (used for tax/PMC calculations).
        """

        self.prices = prices
        self.holdings = pd.Series(0.0, index=prices.index)
        self.assets_costs = pd.Series(0.0, index=prices.index)  # For PMC

        self.brokerage_fee_rate = per_asset(brokerage_fee_rate, prices.index)
        self.initial_value = initial_value
        # Aliquota per l'imposta di uscita (net_assets_value / cash_out_costs).
        # Due forme, una sola verita' alla volta:
        # - dict/Series: aliquota esplicita per asset, ed e' quella che vale;
        # - scalare: si deriva dalla quota di titoli di Stato white list (vedi sotto).
        self.tax_rates = (per_asset(tax_rate, prices.index, default=0.26)
                          if isinstance(tax_rate, (dict, pd.Series)) else None)
        self.tax_rate = float(tax_rate) if self.tax_rates is None else 0.26
        # Quota di titoli di Stato white list per asset (0..1), certificata dall'emittente.
        # Sulla quota sovrana la base imponibile e' ridotta al 48,08% e l'aliquota effettiva
        # e' 12,5% (art. 2 D.L. 138/2011, D.M. 13/12/2011, circ. 19/E/2014): 0,4808 x 26% = 12,5%.
        # Usata solo quando l'aliquota non e' esplicita per asset.
        self.gov_share = dict(gov_share or {})
        self.gov_rate = gov_rate

        if ter is None:
            self.ter = pd.Series(0.0, index=prices.index, dtype='float64')
        else:
            self.ter = per_asset(ter, prices.index)

        # L'imposta di bollo non e' piu' un parametro separato: e' un costo annuo di
        # detenzione, e vive dentro `ter` (default 0,2% nell'interfaccia). Tenerla
        # separata la faceva contare due volte quando l'utente scriveva 0,2% in
        # "costi annuali" (#73).
        #
        # `bollo_rate` resta accettato per retrocompatibilita' (le chiamate scritte
        # prima del #73 continuano a funzionare e a dare gli stessi numeri), ma e'
        # deprecato: viene sommato ai costi annui. Chi non lo passa non paga nulla, cosi'
        # il bollo non si conta due volte quando e' gia' nel campo dei costi annui.
        if bollo_rate is not None:
            warnings.warn(
                "bollo_rate e' deprecato: l'imposta di bollo e' un costo annuo di detenzione, "
                "va inclusa in annual_costs_rate (0,002 = 0,2%). Il valore passato viene "
                "comunque applicato, sommato ai costi annui.",
                DeprecationWarning, stacklevel=2)
            if float(bollo_rate):
                self.ter = self.ter + float(bollo_rate) / 252

    @classmethod
    def from_weights(cls, prices, value, weights, brokerage_fee_rate, annual_costs_rate,
                     tax_rate: float = 0.26, bollo_rate: float = None,
                     gov_share: dict = None, gov_rate: float = 0.125):
        """
        Factory method to create a Portfolio and immediately allocate
        capital based on target weights at T=0.

        Args:
            prices (pd.Series): Prices of assets at T=0.
            value (float): Total starting capital.
            weights (dict): Target allocation weights {asset: weight}.
            brokerage_fee_rate: commissione per transazione (scalare o per asset).

        Returns:
            Portfolio: An initialized Portfolio instance with holdings.
        """
        # 1. Instantiate the empty portfolio
        ter = per_asset(annual_costs_rate, prices.index) / 252
        portfolio = cls(
            prices=prices,
            initial_value=value,
            brokerage_fee_rate=brokerage_fee_rate,
            ter=ter,
            tax_rate=tax_rate,
            bollo_rate=bollo_rate,
            gov_share=gov_share,
            gov_rate=gov_rate,
        )

        fees = {}
        # 2. Allocate capital based on weights.
        # Un peso NEGATIVO apre una posizione corta: le quote sono negative e il ricavato
        # della vendita allo scoperto finanzia i long in eccesso. Senza questo ramo il
        # portafoglio comprerebbe il 130% e ignorerebbe il -30%, e il valore iniziale non
        # sarebbe piu' quello dichiarato (docs/SPECIFICA-PESI-NEGATIVI.md).
        for asset, weight in weights.items():
            if asset not in portfolio.assets or weight == 0:
                continue
            price = prices[asset]
            if not price > 0:
                continue
            fee_rate = float(portfolio.brokerage_fee_rate[asset])
            if weight > 0:
                units = (value * weight) / (price * (1 + fee_rate))
                fees[asset] = -portfolio.buy(price, asset, units)
            else:
                units = (value * weight) / (price * (1 - fee_rate))
                fees[asset] = -portfolio.sell(price, asset, -units)[0]

        return portfolio, fees

    @property
    def assets(self):
        return self.holdings.index

    @property
    def pmc(self):
        return pd.Series([self._pmc(asset) for asset in self.prices.index], index=self.prices.index )

    @property
    def daily_annual_costs(self):
        # `ter` contiene gia' tutto il costo annuo di detenzione, bollo compreso.
        return self.broker_assets_values * self.ter

    @property
    def broker_assets_values(self):
        return self.holdings * self.prices

    @property
    def net_assets_values(self):
         return self.broker_assets_values - self.cash_out_costs()

    @property
    def broker_assets_value(self):
        return self.broker_assets_values.sum()

    @property
    def net_assets_value(self):
        return self.net_assets_values.sum()

    @property
    def weights(self):
        return self.broker_assets_values / self.broker_assets_value if self.broker_assets_value > 0 else pd.Series(0.0, index=self.holdings.index)

    def apply_holding_costs(self) -> None:
        """Applica i costi di detenzione giornalieri, con segno.

        Una posizione long paga il TER e quindi si riduce: ``holdings *= (1 - ter)``.
        Una posizione corta **paga il prestito titoli**: deve crescere in valore assoluto,
        ``holdings *= (1 + ter)``. Con un fattore unico il costo diventava un guadagno
        (specifica pesi negativi, punto 1). La base di carico segue lo stesso fattore, cosi'
        il PMC resta al prezzo di ingresso.
        """
        lungo = 1.0 - self.ter
        corto = 1.0 + self.ter
        fattore = lungo.where(self.holdings >= 0, corto)
        self.holdings *= fattore
        self.assets_costs *= fattore

    def tax_rate_for(self, asset: str) -> float:
        """Aliquota effettiva dell'asset.

        Se l'aliquota e' stata data per asset (dict/Series) quella vince: e' l'unica
        verita' e nessuna formula puo' contraddirla. Altrimenti si deriva dalla quota
        di titoli di Stato white list: 12,5% sulla quota sovrana, 26% sul resto.
        """
        if self.tax_rates is not None:
            return float(self.tax_rates.get(asset, 0.26))
        try:
            quota = float(self.gov_share.get(asset, 0.0) or 0.0)
        except (TypeError, ValueError):
            quota = 0.0
        quota = min(max(quota, 0.0), 1.0)
        return (1.0 - quota) * float(self.tax_rate) + quota * float(self.gov_rate)

    def _pmc(self, asset):
        """
        Internal method to calculate the Purchase Mean Cost (Average Cost Basis) for an asset.
        Returns the cost basis per unit (cost / units) or 0.0 if no holdings exist.
        """
        h = self.holdings[asset]
        if abs(h) < 1e-12:
            return 0.0
        # Vale anche per le corte: aprendo una short a P il costo di carico e' -N*P,
        # quindi PMC = -N*P / -N = P. Senza questo la plusvalenza alla chiusura e' sbagliata.
        return self.assets_costs[asset] / h

    @contextmanager
    def simulate_transactions(self):
        """
        Context manager that temporarily allows mutations to the portfolio,
        restoring the original state on exit.
        """
        saved_holdings = self.holdings.copy()
        saved_costs = self.assets_costs.copy()
        try:
            yield self
        finally:
            self.holdings = saved_holdings
            self.assets_costs = saved_costs


    def buy(self, price: float, asset: str, units: float):
        """
        Executes a purchase order for a specific asset.

        Args:
            price (float): The current market price of the asset.
            asset (str): The symbol of the asset to buy.
            units (float): The quantity of units to purchase.

        Returns:
            float: The total brokerage fee incurred for this transaction.

        Side Effects:
            - Increases holdings for the specified asset.
            - Updates asset cost basis (assets_costs).
        """
        fee = units * price * float(self.brokerage_fee_rate[asset])
        # Il costo di carico comprende la commissione: e' quanto si e' pagato per unita',
        # ed e' la base della plusvalenza (issue #87).
        cost_basis = units * price + fee

        self.holdings[asset] += units
        self.assets_costs[asset] += cost_basis

        return fee

    def sell(self, price: float, asset: str, units: float, tax_rate: float = None):
        """
        Executes a sale order for a specific asset, calculating tax and fees.

        Args:
            price (float): The current market price of the asset.
            asset (str): The symbol of the asset to sell.
            units (float): The quantity of units to sell.
            tax_rate (float): The capital gains tax rate applied to profits. Defaults to 0.26 (26%).

        Returns:
            tuple: A tuple of (transaction_fee, capital_gains_tax).

        La plusvalenza tassata e' ``quote x (prezzo - PMC) - commissione``: il PMC comprende
        la commissione d'acquisto (vedi ``buy``) e la commissione di vendita riduce il
        corrispettivo. Senza questo, l'imposta si calcolerebbe su un guadagno piu' grande
        di quello vero (issue #87).

        Side Effects:
            - Decreases holdings for the specified asset.
            - Updates asset cost basis (assets_costs).
            - Raises ValueError if attempting to sell more than held.
        """
        disponibile = self.holdings[asset]
        if disponibile > 0:
            if units > disponibile * 1.0001:
                raise ValueError("Cannot sell more than held")
            # Tolleranza: un eccesso dell'ordine dell'1e-4 e' arrotondamento, non una short.
            units = min(units, disponibile)
        pmc = self._pmc(asset)
        rate = self.tax_rate_for(asset) if tax_rate is None else tax_rate
        fee_tot = units * price * float(self.brokerage_fee_rate[asset])

        # Una vendita puo' fare due cose: chiudere una parte del long, e - se le quote
        # superano il posseduto, o la posizione e' gia' corta - aprire o aumentare una short.
        quota_lunga = min(units, max(disponibile, 0.0))
        quota_corta = units - quota_lunga

        tax = 0.0
        if quota_lunga > 0:
            fee_lunga = quota_lunga * price * float(self.brokerage_fee_rate[asset])
            # Il corrispettivo e' al netto della commissione di vendita (issue #87).
            tax = max(0.0, quota_lunga * (price - pmc) - fee_lunga) * rate
            self.holdings[asset] -= quota_lunga
            self.assets_costs[asset] -= quota_lunga * pmc

        if quota_corta > 0:
            # Vendita allo scoperto: nessuna plusvalenza realizzata, la base di carico
            # diventa negativa al prezzo di ingresso (al netto della commissione), cosi'
            # PMC resta il prezzo di ingresso e la chiusura tassa (PMC - prezzo).
            fee_corta = quota_corta * price * float(self.brokerage_fee_rate[asset])
            self.holdings[asset] -= quota_corta
            self.assets_costs[asset] -= (quota_corta * price - fee_corta)

        return (fee_tot, tax)

    def cover(self, price: float, asset: str, units: float, tax_rate: float = None):
        """Riacquista quote per ridurre una posizione corta. Ritorna (commissione, imposta).

        Sulla chiusura di una short la plusvalenza e' ``PMC - prezzo`` per le quote chiuse,
        al netto della commissione: e' il caso simmetrico della vendita (specifica pesi
        negativi, punti 3 e 4). Se la short va in perdita non c'e' compensazione: il motore
        tassa solo gli utili realizzati.
        """
        h = self.holdings[asset]
        if h >= 0:
            raise ValueError("cover richiesto su una posizione non corta")
        units = min(units, -h)
        pmc = self._pmc(asset)
        rate = self.tax_rate_for(asset) if tax_rate is None else tax_rate
        fee = units * price * float(self.brokerage_fee_rate[asset])
        tax = max(0.0, units * (pmc - price) - fee) * rate
        self.holdings[asset] += units
        self.assets_costs[asset] += units * pmc
        return (fee, tax)

    def execute(self, asset: str, units: float, tax_rate: float = None):
        """Esegue l'ordine giusto per il segno delle quote E della posizione.

        ``units < 0`` vende (o aumenta una short); ``units > 0`` compra (o chiude una short).
        Ritorna sempre ``(commissione, imposta)``, cosi' il ribilanciamento non deve piu'
        assumere che il ramo di acquisto produca zero imposte.
        """
        price = self.prices[asset]
        if units < 0:
            # Da long a short non si passa con un ordine solo (sell rifiuta di superare il
            # posseduto): prima si chiude il long, poi si apre la short con il resto.
            posseduto = self.holdings[asset]
            if posseduto > 0 and -units > posseduto:
                f1, t1 = self.sell(price, asset, posseduto, tax_rate)
                f2, t2 = self.sell(price, asset, -units - posseduto, tax_rate)
                return (f1 + f2, t1 + t2)
            return self.sell(price, asset, -units, tax_rate)
        if units > 0:
            if self.holdings[asset] < 0:
                return self.cover(price, asset, units, tax_rate)
            fee = self.buy(price, asset, units)
            return (fee, 0.0)
        return (0.0, 0.0)

    def trade(self, asset: str, units: float, tax_rate: float = None):
        """
        Convenience method to handle buying or selling an asset based on the sign of units.

        Args:
            asset (str): The symbol of the asset to trade.
            units (float): The quantity to trade. Negative values sell, positive values buy.
            tax_rate (float): The capital gains tax rate for selling. Defaults to 0.26.

        Returns:
            tuple or float: Returns (fee, tax) if selling, or fee if buying.
            Note: Return type is inconsistent with implementation (buy returns float, sell returns tuple).
        """
        price = self.prices[asset]
        return self.sell(price, asset, -units, tax_rate) if units < 0 else self.buy(price, asset, units)

    def cash_out_costs(self, tax_rate: float = None):
        "sell everything — returns a Series of exit costs per asset"

        costs_per_asset = pd.Series(0., index=self.holdings.index)
        with self.simulate_transactions() as temp:
            for asset in temp.holdings.index:
                # tax_rate=None -> aliquota per asset (quota white list).
                # execute() sceglie vendita o riacquisto: una short si chiude comprando.
                fee, tax = temp.execute(asset, -temp.holdings[asset], tax_rate)
                costs_per_asset[asset] = fee + tax

            return costs_per_asset

class Rebalancer:
    """
    Calculates trade requirements to align a portfolio with target asset weights.

    This class determines the necessary buys and sells to reach a target allocation
    based on a specified deviation threshold. It also estimates the associated
    transaction costs and capital gains taxes by interacting with the Portfolio object.

    Attributes:
        target_weights (pd.Series or dict): The desired weight allocation for each asset.
        threshold (float): The minimum absolute weight deviation required to trigger rebalancing.
        tax_rate (float): The capital gains tax rate applied to profitable sales (default 0.26).
    """

    def __init__(self, target_weights, threshold, tax_rate=0.26, rel_threshold=None):
        """
        Initializes the Rebalancer with target configuration.

        Args:
            target_weights (pd.Series or dict): Mapping of asset names to target weights (0.0 to 1.0).
            threshold (float): Rebalancing trigger threshold (e.g., 0.05 for 5% deviation).
            tax_rate (float, optional): Capital gains tax rate. Defaults to 0.26.
            rel_threshold (float, optional): Soglia relativa, espressa come frazione del
                peso obiettivo (0.5 = 50% del peso). Se valorizzata, il ribilanciamento
                scatta quando lo scostamento supera la soglia assoluta **oppure** quella
                relativa (OR). Con None si usa la sola soglia assoluta, come prima.
        """
        # La docstring dichiara 'pd.Series or dict': normalizziamo a Series, che e'
        # l'unico tipo con cui funzionano la sottrazione e l'allineamento per asset.
        self.target_weights = (target_weights if isinstance(target_weights, pd.Series)
                               else pd.Series(target_weights))
        self.threshold = threshold
        self.rel_threshold = rel_threshold
        self.tax_rate = tax_rate

    def rebalance(self, portfolio) -> tuple[dict, dict, dict]:
        """
        Calculates trades required to rebalance the portfolio and estimates costs.

        Compares current portfolio weights against target weights. If the deviation
        for any asset exceeds the threshold, trade units are calculated. The method
        then simulates execution via the portfolio object to determine fees and taxes.

        Args:
            portfolio (Portfolio): The portfolio object containing current positions,
                prices, and methods for `buy` and `sell` to estimate costs.

        Returns:
            tuple[dict, dict, dict]: A tuple containing, in this order:
                - costs (dict): fee per asset, negative (cash out); 0.0 if no rebalance.
                - taxes (dict): capital gains tax per asset, negative; 0.0 if no rebalance.
                - trade_deltas (dict): traded value per asset, positive = buy,
                  negative = sell. All zeros if the threshold is not breached.
        """

        delta = self.target_weights - portfolio.weights

        # Soglia assoluta: scostamento in punti di peso. Vale per tutti gli asset.
        triggers = np.abs(delta) > self.threshold

        # Soglia relativa (opzionale): scostamento in percentuale del proprio peso
        # obiettivo. In OR con quella assoluta, cosi' un comparto piccolo (5% di oro)
        # non deve triplicare prima di essere riportato a target. Gli asset con peso
        # obiettivo nullo non hanno denominatore: restano affidati alla sola soglia
        # assoluta e non producono divisioni per zero.
        if self.rel_threshold is not None:
            base = self.target_weights.where(self.target_weights > 0)
            rel_triggers = (np.abs(delta) / base) > self.rel_threshold
            triggers = triggers | rel_triggers.fillna(False)

        if not triggers.any():
            return {asset: 0.0 for asset in portfolio.assets}, {asset: 0.0 for asset in portfolio.assets}, {asset: 0.0 for asset in portfolio.assets}

        V = portfolio.broker_assets_value
        if not np.isfinite(V) or V <= 0:
            raise ValueError(
                "Valore del portafoglio nullo o non finito all'atto del ribilanciamento: "
                "verificare che ogni asset selezionato abbia un prezzo valido alla data iniziale."
            )
        V_prime = V
        converged = False
        iterations = 0
        max_iterations = 50

        while not converged:
            iterations += 1
            if iterations > max_iterations:
                raise RuntimeError(
                    f"Il ribilanciamento non converge in {max_iterations} iterazioni: "
                    "prezzi non finiti o portafoglio a valore nullo."
                )
            with portfolio.simulate_transactions() as temp:
                trades = {
                    asset: (self.target_weights[asset] * V_prime / temp.prices[asset]) - temp.holdings[asset]
                    for asset in temp.assets
                }

                total_tax, total_cost = 0.0, 0.0
                for asset, units in trades.items():
                    # execute() sceglie la direzione giusta anche con posizioni corte:
                    # vendere aumenta la short (nessuna imposta), comprare la chiude (imposta).
                    fee, tax = temp.execute(asset, units)
                    total_tax += tax
                    total_cost += fee

            new_V_prime = V - total_tax - total_cost
            if not np.isfinite(new_V_prime):
                raise ValueError(
                    "Valore del portafoglio non finito durante il ribilanciamento "
                    "(prezzi NaN nella finestra selezionata?)."
                )
            converged = abs(new_V_prime / V_prime - 1) < 1e-8
            V_prime = new_V_prime

        # Apply trades to the real portfolio
        trade_deltas = {}
        taxes = {k: 0. for k in portfolio.prices.index}
        costs = {k: 0. for k in portfolio.prices.index}
        for asset, units in trades.items():
            trade_deltas[asset] = units * portfolio.prices[asset]
            c, t = portfolio.execute(asset, units)
            costs[asset] = -c
            taxes[asset] = -t

        return costs, taxes, trade_deltas

class PortfolioTracker:
    """
    Tracks portfolio performance, returns, and cash flows over time.

    This class maintains a historical log of portfolio values, daily returns,
    compound growth, taxes, transaction costs, and asset-level allocations.
    It is designed to generate DataFrames compatible with reporting tools (e.g., Excel).

    Attributes:
        current_year (int): Tracks the current simulation year for annual cost application.
        prev_value (dict): The various portfolio values from the previous update step.
        compound_return (dict): The various portfolio compounds.
        compound_factor (float): Cumulative return factor since inception.
        log (list): List of dictionaries containing daily performance metrics.
        delta_log (list): List of dictionaries containing daily trade cash flows.
        asset_columns (list): Ordered list of asset names for consistent DataFrame columns.
    """

    def __init__(self, asset_columns: list, begin_date: pd.Timestamp):
        """
        Initializes the tracker with asset schema and start date.

        Args:
            asset_columns (list): List of asset names defining the column order for output.
            begin_date (pd.Timestamp): The starting date of the tracking period.
        """
        self.current_year = begin_date.year

        self.prev_value = {"gross_assets_value": None, "broker_assets_value": None, "net_assets_value": None}
        self.compound_factor = {"gross_assets_value": 1., "broker_assets_value": 1., "net_assets_value": 1.}
        self.compound_return = {"gross_assets_value": [], "broker_assets_value": [], "net_assets_value": []}
        self.log = []
        self.delta_log = []
        self.asset_columns = asset_columns  # Exact column order for Excel

    def _update_compounds(self, portfolio, value_prop, label, valore=None):
        # `valore` permette a update() di passare un valore già calcolato: senza,
        # ogni proprietà veniva ricalcolata una seconda e una terza volta per giorno.
        curr_value = getattr(portfolio, value_prop) if valore is None else valore
        prev_value = self.prev_value[label]

        if prev_value is None:
            self.prev_value[label] = portfolio.initial_value
            self.compound_return[label].append(1.0)
            return
        else:
            daily_ret = curr_value / prev_value - 1.0 if prev_value != 0 else 0.0

        self.prev_value[label] = curr_value
        self.compound_factor[label] *= (1.0 + daily_ret)
        self.compound_return[label].append(self.compound_factor[label])

    def update(self, portfolio, date, gross_portfolio=None, taxes={}, costs={}, trade_deltas={}):

        # Una volta al giorno, non sei: broker, costo di uscita, netto, PMC e costo di
        # detenzione si calcolano da qui e si riusano sia per il compounding sia per la
        # riga di log. Le proprietà del portafoglio restano quelle di prima (e restano
        # disponibili per chi le usa fuori da qui): è cambiato solo quante volte le
        # chiamiamo. Su 12.400 giorni questa ripetizione era la metà del tempo di una
        # simulazione.
        prezzi = portfolio.prices
        valori_broker = portfolio.holdings * prezzi
        valori_net = valori_broker - portfolio.cash_out_costs()
        broker_totale = float(valori_broker.sum())
        net_totale = float(valori_net.sum())

        def _pmc_vettoriale():
            # Stessa formula della proprietà pmc, senza il ciclo Python per asset.
            h = portfolio.holdings.to_numpy(dtype=float)
            c = portfolio.assets_costs.to_numpy(dtype=float)
            return pd.Series(np.where(np.abs(h) > 1e-12, c / np.where(np.abs(h) > 1e-12, h, 1.0), 0.0),
                              index=prezzi.index)

        gross_valori = None
        gross_totale = None
        if gross_portfolio is not None:
            gross_valori = gross_portfolio.holdings * gross_portfolio.prices
            gross_totale = float(gross_valori.sum())
            self._update_compounds(gross_portfolio, 'broker_assets_value', 'gross_assets_value',
                                   valore=gross_totale)
        self._update_compounds(portfolio, 'broker_assets_value', 'broker_assets_value', valore=broker_totale)
        self._update_compounds(portfolio, 'net_assets_value', 'net_assets_value', valore=net_totale)

        # Build asset value row (align with expected columns)
        def _per_asset(serie):
            return serie.reindex(self.asset_columns, fill_value=0.0)

        prices_dict = {f"Price_{k}": v for k, v in _per_asset(prezzi).to_dict().items()}
        pmc_dict = {f"PMC_{k}": v for k, v in _per_asset(_pmc_vettoriale()).to_dict().items()}
        broker_dict = {f"Broker_{k}": v for k, v in _per_asset(valori_broker).to_dict().items()}
        net_dict = {f"Net_{k}": v for k, v in _per_asset(valori_net).to_dict().items()}
        costs_holding_dict = {f"HoldingCost_{k}": v
                              for k, v in _per_asset(valori_broker * portfolio.ter).to_dict().items()}

        gross_dict = {}
        gross_value = None
        if gross_portfolio is not None:
            gross_dict = {f"Gross_{k}": v for k, v in _per_asset(gross_valori).to_dict().items()}
            gross_value = gross_totale

        taxes_dict = {f"Tax_{k}": v for k, v in taxes.items()}
        costs_trade_dict = {f"TradeCost_{k}": v for k, v in costs.items()}

        log_entry = {
            'Date': date,
            'BrokerPortfolioValue': broker_totale,
            'Net': net_totale,
            **prices_dict, **pmc_dict, **broker_dict, **net_dict, **costs_holding_dict,
            **taxes_dict, **costs_trade_dict,
        }
        if gross_portfolio is not None:
            log_entry['GrossPortfolioValue'] = gross_value
            log_entry.update(gross_dict)
        self.log.append(log_entry)

        # Log entry for df_log_delta
        if trade_deltas is None:
            trade_deltas = {col: 0.0 for col in self.asset_columns}

        # Align trade deltas with asset columns, keep internal sign (positive=buy, negative=sell)
        delta_row = {col: trade_deltas.get(col, 0.0) for col in self.asset_columns}
        delta_row['Date'] = date
        self.delta_log.append(delta_row)

    def to_dataframes(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        """
        Converts internal logs into pandas DataFrames.

        Constructs the final performance and trade logs, ensuring column order
        matches the initialization schema. Sets 'Date' as the index for both DataFrames.

        Returns:
            tuple[pd.DataFrame, pd.DataFrame]:
                - df_log: Performance log containing returns, values, taxes, costs, and asset holdings.
                - df_log_delta: Trade log containing monetary trade deltas per asset.
        """
        df_log = pd.DataFrame(self.log).set_index('Date')
        df_log_delta = pd.DataFrame(self.delta_log).set_index('Date')

        df_log = df_log

        df_log_delta = df_log_delta[self.asset_columns]

        return df_log, df_log_delta
