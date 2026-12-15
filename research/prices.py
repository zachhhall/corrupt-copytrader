"""Daily closes for every ticker traded + SPY, 2024-now (Yahoo via yfinance)."""
import pandas as pd, yfinance as yf
from research.common import path

def main():
    t = pd.concat([pd.read_csv(path(f)) for f in ("house_trades.csv", "senate_trades.csv")])
    tick = sorted(set(t.ticker.astype(str).str.replace(".", "-", regex=False)) | {"SPY"})
    print("tickers:", len(tick))
    frames = []
    for i in range(0, len(tick), 150):
        d = yf.download(tick[i:i + 150], start="2023-12-01", auto_adjust=True, progress=False, threads=True)["Close"]
        if isinstance(d, pd.Series): d = d.to_frame(tick[i])
        frames.append(d); print(f"  {i + 150}/{len(tick)}", flush=True)
    px = pd.concat(frames, axis=1)
    px = px.loc[:, px.notna().sum() > 20]
    px.to_csv(path("prices.csv.gz"), float_format="%.4f")
    print("price series kept:", px.shape[1], "days:", px.shape[0])
