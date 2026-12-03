"""Funzioni condivise dalle pagine dell'app Streamlit.

Moduli:
- `stato`: inizializzazione di `st.session_state`, caricamento dei file e dei dati dimostrativi,
  mappatura, compatibilità ed elaborazione (chiama la libreria `ptcdc`);
- `filtri`: filtri globali della barra laterale (periodo, strutture) e fact filtrata;
- `grafici`: opzioni ECharts pronte (barre, linee, heatmap, sankey, imbuto, piramide, torta) e `mostra`;
- `mappe`: mappe pydeck (coropleta dei comuni, sedi) senza chiavi esterne;
- `formati`: numeri, percentuali, euro, durate e date all'italiana;
- `componenti`: riga di KPI, stato vuoto, note di metodo, controllo dei moduli disponibili.

Regola generale: a schermo vanno solo dati aggregati, mai righe di singoli accessi o pazienti.
"""
