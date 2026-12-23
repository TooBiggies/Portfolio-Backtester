import pandas as pd
import numpy as np
from engine import *

# =============================================================================
# CICLO DI EVOLUZIONE - Crea i due DataFrame
# =============================================================================

def run_portfolio_evolution(df_prices: pd.DataFrame, 
                            initial_value: float,
                            initial_weights: dict,
                            rebalance_threshold: float,
                            tax_rate: float = 0.26,
                            brokerage_fee_rate: float = 0.0,
                            asset_columns: list = None,
                            rel_rebalance_threshold: float = None):
    """
    Runs the portfolio evolution through time and returns df_log and df_log_delta.
    
    Parameters:
    -----------
    df_prices : pd.DataFrame
        Historical prices with Date as index and assets as columns
    initial_value : float
        Starting portfolio value
    initial_weights : dict
        Target weights for each asset (must sum to 1)
    rebalance_threshold : float
        Threshold for triggering rebalance (e.g., 0.05 for 5% drift)
    tax_rate : float
        Capital gains tax rate
    brokerage_fee_rate : float
        Transaction cost rate
    asset_columns : list
        Exact column order for output (matches Excel headers)
    
    Returns:
    --------
    df_log : pd.DataFrame
        Daily portfolio metrics and asset values
    df_log_delta : pd.DataFrame
        Daily trade deltas (monetary value per asset)
    """
    
    if asset_columns is None:
        asset_columns = ['VTSIM', 'SPYSIM', 'VXUSSIM', 'GLDSIM', 'CASHX', 
                         'SHYSIM', 'IEFSIM', 'TLTSIM', 'ZROZSIM', 'KMLMSIM', 'DBMFSIM']
    
    # Inizializza il tracker
    tracker = PortfolioTracker(asset_columns=asset_columns)
    rebalancer = Rebalancer(target_weights=pd.Series(initial_weights), 
                           threshold=rebalance_threshold, 
                           tax_rate=tax_rate,
                           rel_threshold=rel_rebalance_threshold)
    
    # Costi cumulati (come ptf.tax e ptf.TransactionalCost nell'originale)
    cumulative_tax = 0.0
    cumulative_cost = 0.0
    
    dates = df_prices.index
    n_days = len(dates)
    
    # =============================================================================
    # T=0: STATO INIZIALE (ancora nessuna operazione)
    # =============================================================================
    initial_prices = df_prices.iloc[0]
    portfolio = Portfolio(prices=initial_prices, 
                         initial_value=initial_value, 
                         brokerage_fee_rate=brokerage_fee_rate)
    
    # Inizializza le posizioni in base ai pesi iniziali
    for asset, weight in initial_weights.items():
        if asset in portfolio.assets and weight > 0:
            units = (initial_value * weight) / initial_prices[asset]
            portfolio.buy(initial_prices[asset], asset, units)
    
    # Log initial state (t=0)
    tracker.update(portfolio, 
                   date=dates[0], 
                   taxes=0.0, 
                   costs=0.0, 
                   trade_deltas={col: 0.0 for col in asset_columns})
    
    # =============================================================================
    # T=1 a N: CICLO DI EVOLUZIONE
    # =============================================================================
    for i in range(1, n_days):
        # 1. Aggiorna i prezzi
        current_prices = df_prices.iloc[i]
        portfolio.prices = current_prices
        
        # 2. Controlla ed esegue il ribilanciamento
        cost, tax, trade_deltas = rebalancer.rebalance(portfolio)
        
        # 3. Accumula i costi (come ptf.tax nell'originale)
        cumulative_tax += tax
        cumulative_cost += cost
        
        # 4. Registra lo stato
        tracker.update(portfolio, 
                       date=dates[i], 
                       taxes=tax, 
                       costs=cost, 
                       trade_deltas=trade_deltas)
    
    # =============================================================================
    # RESTITUISCE I DATAFRAME
    # =============================================================================
    df_log, df_log_delta = tracker.to_dataframes()
    
    return df_log, df_log_delta


# =============================================================================
# HELPER: prepara il DataFrame dei prezzi dal CSV caricato
# =============================================================================

def load_data():
    return pd.read_csv("./Timeseries.csv", sep=";")


def preprocess_data(df, begin_date="2020-01-02", end_date="2026-01-20"):
    """Preprocess dataframe to match old code expectations"""
    df = df.copy()
    df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
    df = df[(df["Date"]>=pd.to_datetime(begin_date))].copy()
    df = df[(df["Date"]<=pd.to_datetime(end_date))].copy()
    df = df.reset_index(drop=True)
    return df


def prepare_price_dataframe(df_raw, asset_columns=None, date_column='Date'):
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
    df = df_raw.copy()
    
    if asset_columns is None:
        # Rilevamento automatico: esclude la colonna Date
        asset_columns = [col for col in df.columns if col != date_column]
    
    # Imposta Date come indice
    df_prices = df.set_index(date_column)[asset_columns]
    
    return df_prices


# =============================================================================
# ESEMPIO D'USO (pipeline completa)
# =============================================================================

if __name__ == "__main__":
    # 1. CARICA I DATI
    df_raw = load_data()
    df_raw = preprocess_data(df_raw)
    
    print(f"Loaded {len(df_raw)} rows")
    print(f"Columns: {list(df_raw.columns)}")
    print(f"Date range: {df_raw['Date'].min()} to {df_raw['Date'].max()}")
    
    # 2. COLONNE DEGLI ASSET (devono combaciare con le intestazioni del foglio Excel)
    # Da adattare alle colonne presenti davvero in Timeseries.csv
    asset_columns = ['VTSIM', 'SPYSIM', 'VXUSSIM', 'GLDSIM', 'CASHX', 
                     'SHYSIM', 'IEFSIM', 'TLTSIM', 'ZROZSIM', 'KMLMSIM', 'DBMFSIM']
    
    # Tieni solo le colonne presenti nei dati
    available_columns = [col for col in asset_columns if col in df_raw.columns]
    print(f"\nUsing {len(available_columns)} assets: {available_columns}")
    
    # 3. PREPARA IL DATAFRAME DEI PREZZI
    df_prices = prepare_price_dataframe(df_raw, asset_columns=available_columns)
    
    # Allocazione iniziale (deve sommare a 1)
    initial_weights = {
        'VTSIM': 0.60,
        'SPYSIM': 0.00,
        'VXUSSIM': 0.00,
        'GLDSIM': 0.10,
        'CASHX': 0.00,  # Liquidita'
        'SHYSIM': 0.00,
        'IEFSIM': 0.00,
        'TLTSIM': 0.00,
        'ZROZSIM': 0.25,
        'KMLMSIM': 0.00,
        'DBMFSIM': 0.05,
    }
    
    # Esegue l'evoluzione
    df_log, df_log_delta = run_portfolio_evolution(
        df_prices=df_prices,
        initial_value=10000,
        initial_weights=initial_weights,
        rebalance_threshold=0.1,
        tax_rate=0.26,
        brokerage_fee_rate=0.0029,
        asset_columns=list(initial_weights.keys())
    )
    
    # Mostra i risultati
    print("=== df_log (first 5 rows) ===")
    print(df_log.head())
    print(f"\nShape: {df_log.shape}")
    print(f"Columns: {list(df_log.columns)}")
    
    print("\n=== df_log_delta (first 5 rows) ===")
    print(df_log_delta.head())
    print(f"\nShape: {df_log_delta.shape}")
    
    # Esporta in Excel (stesso formato dell'originale)
    df_log.to_excel("new_portfolio_log.xlsx")
    df_log_delta.to_excel("new_portfolio_delta_log.xlsx")