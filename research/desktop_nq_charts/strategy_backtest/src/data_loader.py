"""加载并清洗 Kaggle NQ 1分钟历史数据。"""

from pathlib import Path

import pandas as pd

RAW_PATH = Path(__file__).resolve().parents[1] / "data" / "raw" / "Dataset_NQ_1min_2022_2025.csv"
PROCESSED_PATH = Path(__file__).resolve().parents[1] / "data" / "processed" / "nq_1min.parquet"

NY_TZ = "America/New_York"


def load_raw(path: Path = RAW_PATH) -> pd.DataFrame:
    df = pd.read_csv(path)
    df["timestamp"] = pd.to_datetime(df["timestamp ET"], format="%m/%d/%Y %H:%M")
    df["timestamp"] = df["timestamp"].dt.tz_localize(NY_TZ, ambiguous="infer", nonexistent="shift_forward")
    df = df.drop(columns=["timestamp ET"]).set_index("timestamp").sort_index()
    df = df.rename(columns={"Vwap_RTH": "vwap_rth", "Vwap_ETH": "vwap_eth"})
    return df


def save_processed(df: pd.DataFrame, path: Path = PROCESSED_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path)


def load_processed(path: Path = PROCESSED_PATH) -> pd.DataFrame:
    return pd.read_parquet(path)


if __name__ == "__main__":
    df = load_raw()
    print(f"loaded {len(df):,} rows, {df.index.min()} -> {df.index.max()}")
    print(df.head())
    save_processed(df)
    print(f"saved processed parquet to {PROCESSED_PATH}")
