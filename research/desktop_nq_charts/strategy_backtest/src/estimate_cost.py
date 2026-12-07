"""查询 Databento MNQ 1分钟 OHLCV 历史数据的预估费用(下单前先查,不直接下载)。"""

import os

import databento as db

os.environ.setdefault("DATABENTO_API_KEY", "")
for line in open(os.path.join(os.path.dirname(__file__), "..", ".env")):
    key, _, value = line.strip().partition("=")
    if key:
        os.environ[key] = value

client = db.Historical(os.environ["DATABENTO_API_KEY"])

DATASET = "GLBX.MDP3"
SCHEMA = "ohlcv-1m"
SYMBOLS = ["MNQ.c.0"]
STYPE_IN = "continuous"
START = "2023-01-01"
END = "2025-12-12"

cost = client.metadata.get_cost(
    dataset=DATASET,
    symbols=SYMBOLS,
    schema=SCHEMA,
    start=START,
    end=END,
    stype_in=STYPE_IN,
)
print(f"estimated cost for {SYMBOLS} {SCHEMA} {START} -> {END}: ${cost:.4f}")
