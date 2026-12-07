"""从 Databento 下载 MNQ 1分钟 OHLCV 历史数据,保存原始 DBN 文件和处理后的 parquet。"""

import os
from pathlib import Path

import databento as db
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_PATH = PROJECT_ROOT / "data" / "raw" / "mnq_1min.dbn.zst"
PROCESSED_PATH = PROJECT_ROOT / "data" / "processed" / "mnq_1min.parquet"

DATASET = "GLBX.MDP3"
SCHEMA = "ohlcv-1m"
SYMBOLS = ["MNQ.c.0"]
STYPE_IN = "continuous"
START = "2023-01-01"
END = "2025-12-12"

NY_TZ = "America/New_York"


def load_env():
    for line in open(PROJECT_ROOT / ".env"):
        key, _, value = line.strip().partition("=")
        if key:
            os.environ[key] = value


def fetch_and_save():
    load_env()
    client = db.Historical(os.environ["DATABENTO_API_KEY"])

    RAW_PATH.parent.mkdir(parents=True, exist_ok=True)
    data = client.timeseries.get_range(
        dataset=DATASET,
        symbols=SYMBOLS,
        schema=SCHEMA,
        start=START,
        end=END,
        stype_in=STYPE_IN,
    )
    data.to_file(str(RAW_PATH))
    print(f"saved raw DBN to {RAW_PATH}")

    df = data.to_df()
    df.index = df.index.tz_convert(NY_TZ)
    df.index.name = "timestamp"
    df = df[["open", "high", "low", "close", "volume"]].sort_index()

    PROCESSED_PATH.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(PROCESSED_PATH)
    print(f"saved {len(df):,} rows, {df.index.min()} -> {df.index.max()}")
    print(f"processed parquet: {PROCESSED_PATH}")
    return df


if __name__ == "__main__":
    fetch_and_save()
