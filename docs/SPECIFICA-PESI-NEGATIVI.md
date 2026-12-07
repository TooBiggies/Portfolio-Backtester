# Pesi negativi: la specifica

Documento di lavoro per la issue #127. Non descrive codice esistente: fissa le regole che
l'implementazione deve rispettare, così che la revisione riguardi i numeri e non le
intenzioni.

## Il vincolo

Il vincolo non è «i pesi negativi sono ammessi», ma **la somma netta resta 100%**:

```
Σ w_i = 1,0          sempre
Σ |w_i| ≥ 1,0        esposizione lorda, libera di superare il 100%
w_i ∈ (−∞, +∞)       un peso può essere negativo
```

| Portafoglio | Pesi | Netto | Lordo (Σ\|w\|) | Leva (long / capitale) |
|---|---|---:|---:|---:|
| long-only | +100% | 100% | 100% | 1,0 |
| 130/30 | +130%, −30% | 100% | 160% | 1,3 |
| copertura valutaria | +200% azionario, −100% valuta | 100% | 300% | 2,0 |

**Lordo e leva non sono lo stesso numero, e confonderli è facile.** Il lordo somma i valori
assoluti delle posizioni; la leva è il rapporto fra attività e capitale proprio. Con una short
da −100% che finanzia il long, i proventi della short *sono* il debito: il capitale investito
è 200 su 100 di capitale proprio, cioè leva 2, mentre il lordo conta 300 perché conta due
volte la stessa cosa — una come posizione corta, una come finanziamento.

L'ultima riga è il caso che ha motivato la richiesta: senza pesi negativi non si rappresenta
un portafoglio azionario coperto dal rischio cambio, perché la copertura è una posizione
corta sulla valuta.

## Cosa deve cambiare, e perché non basta la validazione

Oggi il rifiuto sta in `backtester.py` (`I pesi non possono essere negativi`). Togliere quel
controllo non produce un risultato sbagliato in modo visibile: ne produce quattro.

**1. Costi di detenzione.** `Portfolio.apply_holding_costs` moltiplica le quote per
`(1 − ter)`. Su una posizione negativa questo riduce la posizione in valore assoluto, cioè
trasforma un costo in un guadagno: una short paga il prestito titoli, non lo incassa. Serve
un segno che dipenda dalla posizione: `holdings *= (1 − ter)` per i long, `holdings *= (1 + ter)`
per i short.

**2. Prezzo medio di carico.** `Portfolio._pmc` restituisce 0 quando le quote non sono
positive. Su una short il PMC è il prezzo di ingresso, e senza di esso la plusvalenza alla
chiusura è sbagliata per intero. Il costo di carico va tenuto **con segno**: aprendo una short
di N quote a P, `assets_costs = −N·P`, quindi `PMC = assets_costs / holdings = P`.

**3. Vendita.** `Portfolio.sell` rifiuta di vendere più di quanto si possiede
(`Cannot sell more than held`): è il guardiano che oggi impedisce di aprire una short. Deve
valere solo per le posizioni long; su una posizione negativa vendere significa **aumentare**
la short, e non realizza alcun utile.

**4. Chiusura.** `cash_out_costs` chiude tutto vendendo. Su una short la chiusura è un
**acquisto**: la plusvalenza è `(PMC − prezzo) × quote`, e va tassata lì, non sul corrispettivo.
Lo stesso vale per un ribilanciamento che riduce la short: è il ramo «compra» di
`Rebalancer.rebalance`, che oggi restituisce zero imposte per definizione.

## Due scelte da confermare prima di scrivere il codice

**a) Imposta sull'utile di una short.** Il modello attuale tassa solo le plusvalenze
realizzate e non compensa le minusvalenze. Il default coerente è: utile = `(PMC − prezzo di
chiusura) × quote`, tassato all'aliquota dell'asset quando la posizione si chiude, **nessuna
compensazione** se la short va in perdita. È coerente con il resto del motore, ma è
un'approssimazione grossolana: nella realtà fiscale italiana la compensazione fra vendite allo
scoperto e altri redditi ha regole proprie.

**b) Leva e costo del margine.** Il motore non ha un conto liquidità: i proventi della short
finanziano i long in modo implicito, quindi il debito implicito è `1 + Σ|w⁻|` volte il capitale
proprio. Nella realtà quel debito ha un interesse e un rischio di margin call. Il default
naturale è **ignorare il costo del margine** e dichiararlo fra i limiti del calcolo, accanto
alle minusvalenze non compensate. In `summary` vanno esposti entrambi i numeri — esposizione
lorda e leva — perché rispondono a due domande diverse: quanto è grande il portafoglio, e
quanto è indebitato.

## Criterio di accettazione

- `weights={"A": 1.3, "B": -0.3}` calcola e non solleva eccezioni;
- `weights={"A": 1.3, "B": -0.2}` (somma 110%) resta un errore, e il messaggio dice la somma
  **netta**;
- il riepilogo espone esposizione lorda e leva accanto al netto, in pagina e in `summary`;
- test di conservazione: con lordo > 100%, costi a zero e un solo giorno di prezzo, il valore
  del portafoglio segue i pesi e non perde capitale;
- test sui costi di una short: i costi di detenzione devono **ridurre** il risultato, non
  aumentarlo;
- test sulla chiusura: short aperta a 100 e chiusa a 90 su 1 unità, imposta 26% su 10 di utile,
  netto coerente con `PMC − prezzo`;
- i limiti dichiarati nell'app e nel README includono il costo del margine non modellato.

## Perché non è una modifica da mezz'ora

I punti 1 e 2 non producono errori: producono numeri plausibili e sbagliati, il tipo di
difetto che una suite verde non intercetta se nessun test lo cerca apposta. Per questo i test
dell'accettazione sono scritti prima, e toccano un solo giorno di prezzi con un solo asset per
rendere il risultato calcolabile a mano.
