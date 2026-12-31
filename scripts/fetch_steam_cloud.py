#!/usr/bin/env python3
r"""
Fetch public Steam Community Cloud screenshots that are missing from local disk.

Uses:
  1. Steam public screenshot grid pages to enumerate publishedfileids + appids.
  2. Official Steam Web API IPublishedFileService/GetDetails/v1/ (requires
     STEAM_API_KEY env var — get a free key at https://steamcommunity.com/dev/apikey)
     to fetch exact original full-resolution `file_url`, `filename`, and `time_created`.
  3. Compares exact filenames against D:/steam/userdata/1508018900/760/remote and
     downloads ONLY missing screenshots into cloud_cache/steam/<appid>/ (gitignored).

Usage (PowerShell):
    $env:STEAM_API_KEY = "<your-key>"   # Do NOT paste into git or chat
    python E:\game-screenshot-gallery\scripts\fetch_steam_cloud.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
import winreg
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "cloud_cache" / "steam"
INDEX_PATH = CACHE_DIR / "index.json"
LOCAL_STEAM_ROOT = Path(r"D:\steam\userdata\1508018900\760\remote")
DEFAULT_STEAM_ID64 = 76561199468284628


def detect_windows_proxy() -> dict[str, str] | None:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
            if enabled == 1 and server:
                url = server if server.startswith(("http://", "https://")) else f"http://{server}"
                return {"http": url, "https": url}
    except Exception:
        pass
    return None


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})
    proxies = detect_windows_proxy()
    if proxies:
        s.proxies.update(proxies)
    return s


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def list_public_pfids(session: requests.Session, steam_id64: int) -> dict[str, str]:
    """Return {publishedfileid: appid} across all pages of public Steam screenshots."""
    seen: dict[str, str] = {}
    expected_total = 0
    empty_streak = 0
    for page in range(1, 100):
        url = (
            f"https://steamcommunity.com/profiles/{steam_id64}/screenshots/"
            f"?p={page}&sort=newestfirst&browsefilter=myfiles&view=grid&privacy=30"
        )
        pairs: list[tuple[str, str]] = []
        for attempt in range(4):
            try:
                r = session.get(url, timeout=20)
                if r.status_code != 200:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                if expected_total == 0:
                    m_tot = re.search(r"of\s+([\d,]+)</div>", r.text)
                    if m_tot:
                        expected_total = int(m_tot.group(1).replace(",", ""))
                for m_a in re.finditer(r'<a\b([^>]*data-publishedfileid="(\d+)"[^>]*)>', r.text, re.S):
                    attrs, pfid = m_a.group(1), m_a.group(2)
                    m_app = re.search(r'data-appid="(\d+)"', attrs)
                    pairs.append((m_app.group(1) if m_app else "0", pfid))
                if pairs:
                    break
            except Exception:
                pass
            time.sleep(1.0 * (attempt + 1))

        if not pairs:
            empty_streak += 1
            if (expected_total and len(seen) >= expected_total) or empty_streak >= 2:
                break
            continue

        empty_streak = 0
        for aid, pfid in pairs:
            seen[pfid] = aid
        if page == 1 or page % 5 == 0 or len(pairs) < 50:
            print(f"  page {page:2d}: {len(pairs)} items (total unique {len(seen)})")
        if expected_total and len(seen) >= expected_total:
            break
        if len(pairs) < 50 and not expected_total:
            break
        time.sleep(0.2)
    return seen


def fetch_details_via_api(session: requests.Session, api_key: str, pfids: list[str]) -> list[dict[str, Any]]:
    """Use official IPublishedFileService/GetDetails/v1/ (GET) in chunks of 50."""
    params: dict[str, Any] = {
        "key": api_key,
        "includetags": "false",
        "includeadditionalpreviews": "false",
        "includechildren": "false",
        "includekvtags": "false",
        "includevotes": "false",
        "short_description": "false",
    }
    for i, pfid in enumerate(pfids):
        params[f"publishedfileids[{i}]"] = pfid

    for attempt in range(3):
        try:
            r = session.get(
                "https://api.steampowered.com/IPublishedFileService/GetDetails/v1/",
                params=params,
                timeout=30,
            )
            if r.status_code == 401 or r.status_code == 403:
                raise RuntimeError(f"Steam API Key rejected (HTTP {r.status_code}). Check STEAM_API_KEY.")
            if r.status_code == 200:
                return r.json().get("response", {}).get("publishedfiledetails", [])
        except RuntimeError:
            raise
        except Exception:
            time.sleep(1.0 * (attempt + 1))
    return []


def collect_local_filenames() -> dict[str, set[str]]:
    local: dict[str, set[str]] = {}
    if not LOCAL_STEAM_ROOT.exists():
        return local
    for d in LOCAL_STEAM_ROOT.iterdir():
        ss = d / "screenshots"
        if not ss.exists():
            continue
        names = {f.name.lower() for f in ss.iterdir() if f.is_file()}
        if names:
            local[d.name] = names
    return local


def safe_filename(raw: str, pfid: str, posted_ts: int) -> str:
    base = Path(raw.replace("\\", "/")).name if raw else ""
    if not base or not re.search(r"\.(jpg|jpeg|png|webp)$", base, re.I):
        dt = datetime.fromtimestamp(posted_ts).strftime("%Y%m%d%H%M%S") if posted_ts else "0"
        base = f"{dt}_{pfid}.jpg"
    elif not re.search(r"20\d{12}", base) and posted_ts:
        dt = datetime.fromtimestamp(posted_ts).strftime("%Y%m%d%H%M%S")
        base = f"{dt}_{base}"
    return f"{pfid}__{base}"


def download_one(item: dict[str, Any], proxies: dict[str, str] | None) -> tuple[str, bool, str]:
    pfid = item["pfid"]
    aid = item["appid"]
    url = item.get("file_url") or item.get("preview_url") or ""
    dest = CACHE_DIR / aid / item["local_name"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 1024:
        return pfid, False, "exists"
    if not url:
        return pfid, False, "no_url"
    for attempt in range(3):
        try:
            r = requests.get(url, proxies=proxies, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200 and len(r.content) > 1024:
                tmp = dest.with_suffix(dest.suffix + ".tmp")
                tmp.write_bytes(r.content)
                tmp.replace(dest)
                return pfid, True, "ok"
        except Exception as e:
            if attempt == 2:
                return pfid, False, str(e)
            time.sleep(1.0 * (attempt + 1))
    return pfid, False, "failed"


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch missing public Steam Cloud screenshots in full resolution")
    parser.add_argument("--steam-id64", type=int, default=DEFAULT_STEAM_ID64)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    api_key = os.environ.get("STEAM_API_KEY", "").strip()
    if not api_key:
        print(
            "ERROR: STEAM_API_KEY environment variable is not set.\n"
            "Get a free official key at https://steamcommunity.com/dev/apikey (domain: localhost),\n"
            "then run in PowerShell:\n"
            '  $env:STEAM_API_KEY = "<your-key>"\n'
            f"  python {Path(__file__).resolve()}\n"
            "(Do NOT commit or paste your key anywhere.)",
            flush=True,
        )
        return 2

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    session = make_session()
    proxies = detect_windows_proxy()
    if proxies:
        print(f"Using Windows proxy: {proxies['http']}")

    print(f"1/4 Listing public Steam screenshots for {args.steam_id64}...")
    pfid_to_app = list_public_pfids(session, args.steam_id64)
    print(f"    Found {len(pfid_to_app)} public Steam Cloud screenshots.")

    index: dict[str, Any] = load_json(INDEX_PATH, {})
    unknown = [pfid for pfid in pfid_to_app if pfid not in index or not index[pfid].get("file_url")]
    print(f"2/4 Fetching full-res URLs via IPublishedFileService/GetDetails/v1/ ({len(unknown)} items)...")
    for i in range(0, len(unknown), 50):
        chunk = unknown[i : i + 50]
        details = fetch_details_via_api(session, api_key, chunk)
        for d in details:
            pfid = str(d.get("publishedfileid", ""))
            if not pfid or d.get("result") != 1:
                continue
            aid = str(d.get("consumer_appid") or pfid_to_app.get(pfid, "0"))
            raw_fn = d.get("filename", "")
            posted = int(d.get("time_created") or 0)
            index[pfid] = {
                "pfid": pfid,
                "appid": aid,
                "raw_filename": raw_fn,
                "local_name": safe_filename(raw_fn, pfid, posted),
                "title": d.get("title", ""),
                "file_url": d.get("file_url", ""),
                "preview_url": d.get("preview_url", ""),
                "file_size": int(d.get("file_size") or 0),
                "time_created": posted,
            }
        print(f"  details {min(i + 50, len(unknown))}/{len(unknown)}")
        time.sleep(0.12)
    save_json(INDEX_PATH, index)

    local_files = collect_local_filenames()
    all_local_names_flat = {n for s in local_files.values() for n in s}
    to_download: list[dict[str, Any]] = []
    skipped_local = 0
    missing_url = 0
    for pfid in pfid_to_app:
        rec = index.get(pfid)
        if not rec:
            missing_url += 1
            continue
        if not (rec.get("file_url") or rec.get("preview_url")):
            missing_url += 1
            continue
        aid = rec["appid"]
        raw_base = Path(rec.get("raw_filename", "").replace("\\", "/")).name.lower()
        if aid != "0" and raw_base and raw_base in local_files.get(aid, set()):
            skipped_local += 1
            continue
        if aid == "0" and raw_base and raw_base in all_local_names_flat:
            skipped_local += 1
            continue
        to_download.append(rec)

    by_app = Counter(x["appid"] for x in to_download)
    print(f"3/4 Missing from local disk: {len(to_download)} (matched local: {skipped_local}, no detail/url: {missing_url})")
    print(f"    Across {len(by_app)} apps: {by_app.most_common(15)}")

    print(f"4/4 Downloading {len(to_download)} full-res screenshots ({args.workers} threads)...")
    downloaded = 0
    existed = 0
    failed: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(download_one, rec, proxies) for rec in to_download]
        for i, fut in enumerate(as_completed(futs), 1):
            pfid, ok, msg = fut.result()
            if ok:
                downloaded += 1
            elif msg == "exists":
                existed += 1
            else:
                failed.append((pfid, msg))
            if i % 50 == 0 or i == len(to_download):
                print(f"  progress {i}/{len(to_download)} (downloaded={downloaded}, cached={existed}, failed={len(failed)})")

    if failed:
        print("FAILED:", failed[:10])

    summary = {
        "total_public": len(pfid_to_app),
        "skipped_local_match": skipped_local,
        "missing_url": missing_url,
        "cloud_only_total": len(to_download),
        "downloaded_now": downloaded,
        "already_cached": existed,
        "failed": len(failed),
        "by_app": dict(by_app.most_common()),
    }
    save_json(CACHE_DIR / "summary.json", summary)
    print("\nSUMMARY:", json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
