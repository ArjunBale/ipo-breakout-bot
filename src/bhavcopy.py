import io
import zipfile
from datetime import date
import pandas as pd
import requests

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
}

NSE_SERIES_MAP = {
    "EQ": "NSE",
    "BE": "NSE",
    "SM": "NSE_SME",
    "ST": "NSE_SME",
}

BSE_SERIES_MAP = {
    "A": "BSE",
    "B": "BSE",
    "T": "BSE",
    "X": "BSE",
    "XT": "BSE",
    "M": "BSE_SME",
    "MT": "BSE_SME",
}


def _clean_udiff_df(df: pd.DataFrame, target_date: date, series_map: dict) -> pd.DataFrame:
    df.columns = [c.strip() for c in df.columns]
    required = {
        "TradDt", "ISIN", "TckrSymb", "FinInstrmNm",
        "SctySrs", "OpnPric", "HghPric", "LwPric", "ClsPric", "TtlTradgVol"
    }
    if not required.issubset(set(df.columns)) or df.empty:
        return pd.DataFrame()

    # Holiday guard: verify the trade date inside the file matches our target date
    file_date = str(df["TradDt"].iloc[0]).strip()[:10]
    if file_date != target_date.isoformat():
        return pd.DataFrame()

    df["ISIN"] = df["ISIN"].astype(str).str.strip()
    df["SctySrs"] = df["SctySrs"].astype(str).str.strip()
    df["TckrSymb"] = df["TckrSymb"].astype(str).str.strip()
    df["FinInstrmNm"] = df["FinInstrmNm"].astype(str).str.strip()

    # Keep only valid equity ISINs (starts with INE) and target segments
    mask = (
        df["ISIN"].str.startswith("INE")
        & (df["ISIN"].str.len() == 12)
        & df["SctySrs"].isin(series_map.keys())
        & ~df["TckrSymb"].str.endswith("-RE")
        & ~df["FinInstrmNm"].str.upper().str.contains("RIGHTS|WARRANT|ETF", regex=True)
    )
    df = df.loc[mask].copy()
    if df.empty:
        return pd.DataFrame()

    df["segment"] = df["SctySrs"].map(series_map)
    for col in ["OpnPric", "HghPric", "LwPric", "ClsPric", "TtlTradgVol"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["OpnPric", "HghPric", "LwPric", "ClsPric"])
    df["TtlTradgVol"] = df["TtlTradgVol"].fillna(0).astype(int)

    out = df[
        ["ISIN", "TckrSymb", "FinInstrmNm", "segment", "OpnPric", "HghPric", "LwPric", "ClsPric", "TtlTradgVol"]
    ].rename(
        columns={
            "ISIN": "isin",
            "TckrSymb": "symbol",
            "FinInstrmNm": "company_name",
            "OpnPric": "open",
            "HghPric": "high",
            "LwPric": "low",
            "ClsPric": "close",
            "TtlTradgVol": "volume",
        }
    )
    return out.drop_duplicates(subset=["isin"], keep="first")


def fetch_nse_bhavcopy(target_date: date) -> pd.DataFrame:
    ymd = target_date.strftime("%Y%m%d")
    url = f"https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{ymd}_F_0000.csv.zip"
    try:
        resp = requests.get(
            url,
            headers={**HEADERS, "Referer": "https://www.nseindia.com/"},
            timeout=25,
        )
        if resp.status_code != 200:
            return pd.DataFrame()
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            csv_name = [n for n in zf.namelist() if n.lower().endswith(".csv")][0]
            with zf.open(csv_name) as f:
                df = pd.read_csv(f, dtype=str)
        return _clean_udiff_df(df, target_date, NSE_SERIES_MAP)
    except Exception as e:
        print(f"[NSE {target_date}] Skipped ({e})")
        return pd.DataFrame()


def fetch_bse_bhavcopy(target_date: date) -> pd.DataFrame:
    ymd = target_date.strftime("%Y%m%d")
    url = f"https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{ymd}_F_0000.CSV"
    try:
        resp = requests.get(
            url,
            headers={**HEADERS, "Referer": "https://www.bseindia.com/"},
            timeout=25,
        )
        if resp.status_code != 200 or b"TradDt" not in resp.content[:500]:
            return pd.DataFrame()
        df = pd.read_csv(io.BytesIO(resp.content), dtype=str)
        return _clean_udiff_df(df, target_date, BSE_SERIES_MAP)
    except Exception as e:
        print(f"[BSE {target_date}] Skipped ({e})")
        return pd.DataFrame()


def fetch_combined_day(target_date: date) -> pd.DataFrame:
    """
    Fetches NSE (Mainboard + SME) first, then BSE (Mainboard + SME).
    If a stock trades on both exchanges, NSE is kept to avoid duplicate tweets.
    """
    nse_df = fetch_nse_bhavcopy(target_date)
    bse_df = fetch_bse_bhavcopy(target_date)

    if nse_df.empty and bse_df.empty:
        return pd.DataFrame()
    if nse_df.empty:
        return bse_df
    if bse_df.empty:
        return nse_df

    combined = pd.concat([nse_df, bse_df], ignore_index=True)
    return combined.drop_duplicates(subset=["isin"], keep="first")
