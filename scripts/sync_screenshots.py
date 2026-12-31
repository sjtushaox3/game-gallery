#!/usr/bin/env python3
"""
Incremental game screenshot scanner, deduplicator, WebP optimizer, and manifest builder.

Usage:
    D:\windowsconda\envs\apsk\python.exe scripts/sync_screenshots.py
    D:\windowsconda\envs\apsk\python.exe scripts/sync_screenshots.py --dry-run
    D:\windowsconda\envs\apsk\python.exe scripts/sync_screenshots.py --workers 8 --prune
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, ImageStat

try:
    import requests
except ImportError:
    requests = None

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
DATA_DIR = ROOT / "data"
ASSETS_DIR = ROOT / "assets"
THUMBS_DIR = ASSETS_DIR / "thumbs"
FULL_DIR = ASSETS_DIR / "full"
COVERS_DIR = ASSETS_DIR / "covers"

SOURCES_PATH = SCRIPTS_DIR / "sources.json"
CONFIG_PATH = DATA_DIR / "games_config.json"
STEAM_CACHE_PATH = DATA_DIR / "steam_cache.json"
LIBRARY_PATH = DATA_DIR / "library.json"

IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tga"}
THUMB_MAX_W = 640
FULL_MAX_EDGE = 1600
COVER_W, COVER_H = 960, 540


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any, indent: int | None = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=indent), encoding="utf-8")


def slugify(text: str) -> str:
    s = text.lower().strip()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or f"game-{hashlib.md5(text.encode('utf-8')).hexdigest()[:8]}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_timestamp(path: Path) -> tuple[float, str, bool]:
    """Return (unix_ts, 'YYYY-MM-DD HH:MM:SS', has_hms_from_name)."""
    name = path.stem

    patterns: list[tuple[str, str]] = [
        # Steam: 20250809222828_1
        (r"(?<!\d)(20\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(?:_\d+)?", "ymdHMS"),
        # Uncharted / DQ11S: screenshot_20260925_195938 or _20261210111805
        (r"(?<!\d)(20\d{2})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?!\d)", "ymdHMS"),
        # MV1 / Minecraft: 2026-11-01_13-47-37 or 2024-07-04_17.05.02
        (r"(?<!\d)(20\d{2})-(\d{1,2})-(\d{1,2})[_ ](\d{1,2})[-.](\d{1,2})[-.](\d{1,2})(?!\d)", "ymdHMS"),
        # Yakuza / Super Bunny Man: 2025_05_16_23_40_51 or 2024_12_31 21_06_21
        (r"(?<!\d)(20\d{2})_(\d{1,2})_(\d{1,2})[_ ](\d{1,2})_(\d{1,2})_(\d{1,2})(?!\d)", "ymdHMS"),
        # Ubisoft: Riders Republic Steam2025-3-3-23-37-0 or 看门狗22024-7-16-19-22-36
        (r"(20\d{2})-(\d{1,2})-(\d{1,2})-(\d{1,2})-(\d{1,2})-(\d{1,2})(?!\d)", "ymdHMS"),
        # Potion Craft: Screenshot__03_19_2025_13-51-32__509.9068
        (r"__(\d{2})_(\d{2})_(20\d{2})_(\d{2})-(\d{2})-(\d{2})", "mdyHMS"),
        # Battlefield V: BattlefieldV 3.14.2026_13.1.54
        (r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(20\d{2})_(\d{1,2})\.(\d{1,2})\.(\d{1,2})(?!\d)", "mdyHMS"),
        # Windows/WeChat: 2024-07-23 212455
        (r"(20\d{2})-(\d{2})-(\d{2})\s+(\d{2})(\d{2})(\d{2})", "ymdHMS"),
        # GTA clips: 2023-11-16-片段-0001
        (r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)", "ymd"),
    ]

    for pat, fmt in patterns:
        m = re.search(pat, name)
        if not m:
            continue
        try:
            g = [int(x) for x in m.groups()]
            if fmt == "ymdHMS":
                dt = datetime(g[0], g[1], g[2], g[3], g[4], g[5])
            elif fmt == "mdyHMS":
                dt = datetime(g[2], g[0], g[1], g[3], g[4], g[5])
            else:
                dt = datetime(g[0], g[1], g[2], 12, 0, 0)
            if 2010 <= dt.year <= 2035:
                return dt.timestamp(), dt.strftime("%Y-%m-%d %H:%M:%S"), fmt != "ymd"
        except ValueError:
            pass

    mt = path.stat().st_mtime
    dt = datetime.fromtimestamp(mt)
    return mt, dt.strftime("%Y-%m-%d %H:%M:%S"), False


def compute_dhash(img: Image.Image, hash_size: int = 8) -> int:
    small = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    data = small.get_flattened_data() if hasattr(small, "get_flattened_data") else small.getdata()
    px = list(data)
    bits = 0
    for row in range(hash_size):
        offset = row * (hash_size + 1)
        for col in range(hash_size):
            bits = (bits << 1) | (1 if px[offset + col] > px[offset + col + 1] else 0)
    return bits


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def guess_genre_from_steam(genres_en: list[str]) -> str:
    gs = {g.lower() for g in genres_en}
    if "racing" in gs:
        return "racing-sports"
    if "rpg" in gs:
        return "rpg"
    if "strategy" in gs:
        return "strategy-roguelike"
    if "simulation" in gs:
        return "simulation"
    if "sports" in gs:
        return "racing-sports"
    if "action" in gs:
        return "action-adventure"
    if "adventure" in gs:
        return "narrative"
    return "action-adventure"


def resolve_steam_appid(appid: str, steam_cache: dict[str, Any]) -> dict[str, Any]:
    if appid in steam_cache and (steam_cache[appid].get("name_zh") or steam_cache[appid].get("name_en")):
        return steam_cache[appid]
    if requests is None:
        return {"appid": appid, "name_en": f"Steam App {appid}", "name_zh": f"Steam 应用 {appid}", "genres_en": [], "genres_zh": []}
    rec: dict[str, Any] = {"appid": appid, "resolved": False}
    for lang in ("schinese", "english"):
        try:
            r = requests.get(
                f"https://store.steampowered.com/api/appdetails?appids={appid}&l={lang}",
                timeout=12,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            data = r.json().get(appid, {})
            if data.get("success") and data.get("data"):
                d = data["data"]
                if lang == "schinese":
                    rec["name_zh"] = d.get("name", "")
                    rec["genres_zh"] = [g["description"] for g in d.get("genres", [])]
                else:
                    rec["name_en"] = d.get("name", "")
                    rec["genres_en"] = [g["description"] for g in d.get("genres", [])]
                    rec["resolved"] = True
        except Exception as e:
            rec[f"err_{lang}"] = str(e)
        time.sleep(0.1)
    steam_cache[appid] = rec
    save_json(STEAM_CACHE_PATH, steam_cache)
    return rec


def collect_candidates(
    sources: dict[str, Any],
    config: dict[str, Any],
    steam_cache: dict[str, Any],
) -> tuple[list[dict[str, Any]], bool]:
    candidates: list[dict[str, Any]] = []
    config_dirty = False
    appid_map = config.setdefault("appid_to_slug", {})
    games_cfg = config.setdefault("games", {})
    nonsteam_map = sources.get("steam_nonsteam_map", {})
    claimed_paths: set[str] = set()

    # 1. Steam userdata
    for root_str in sources.get("steam_userdata_roots", []):
        ud_root = Path(root_str)
        if not ud_root.exists():
            continue
        for uid_dir in sorted(ud_root.iterdir()):
            remote = uid_dir / "760" / "remote"
            if not remote.exists():
                continue
            for app_dir in sorted(remote.iterdir()):
                ss_dir = app_dir / "screenshots"
                if not ss_dir.exists():
                    continue
                imgs = sorted(
                    f for f in ss_dir.iterdir()
                    if f.is_file() and f.suffix.lower() in IMG_EXTS
                )
                if not imgs:
                    continue
                aid = app_dir.name
                if aid in nonsteam_map:
                    gslug = nonsteam_map[aid]["game_slug"]
                    plat = nonsteam_map[aid]["platform"]
                elif aid in appid_map:
                    gslug = appid_map[aid]
                    plat = "Steam"
                elif len(aid) < 15 and aid.isdigit():
                    info = resolve_steam_appid(aid, steam_cache)
                    name_en = info.get("name_en") or info.get("name_zh") or f"Steam App {aid}"
                    name_zh = info.get("name_zh") or name_en
                    gslug = slugify(name_en)
                    while gslug in games_cfg and appid_map.get(aid) != gslug:
                        gslug = f"{gslug}-{aid}"
                    appid_map[aid] = gslug
                    games_cfg[gslug] = {
                        "name_zh": name_zh,
                        "name_en": name_en,
                        "genre": guess_genre_from_steam(info.get("genres_en", [])),
                        "platform": "Steam",
                        "tags": info.get("genres_zh", [])[:3],
                    }
                    plat = "Steam"
                    config_dirty = True
                    print(f"  [NEW Steam AppID] {aid} -> {name_zh} ({gslug})")
                else:
                    print(f"  [WARN] Unmapped non-Steam Steam shortcut folder: {aid} ({len(imgs)} files)")
                    continue

                for f in imgs:
                    claimed_paths.add(str(f.resolve()).lower())
                    candidates.append({
                        "path": f,
                        "game_slug": gslug,
                        "platform": plat,
                        "collection": "screenshot",
                        "source_id": f"steam:{aid}",
                        "priority": 90,
                    })

    # 1b. Steam Cloud cache (downloaded via scripts/fetch_steam_cloud.py)
    for root_str in sources.get("steam_cloud_roots", []):
        cloud_root = Path(root_str)
        if not cloud_root.exists():
            continue
        for app_dir in sorted(cloud_root.iterdir()):
            if not app_dir.is_dir():
                continue
            imgs = sorted(
                f for f in app_dir.iterdir()
                if f.is_file() and f.suffix.lower() in IMG_EXTS
            )
            if not imgs:
                continue
            aid = app_dir.name
            if aid in nonsteam_map:
                gslug = nonsteam_map[aid]["game_slug"]
                plat = nonsteam_map[aid]["platform"]
            elif aid in appid_map:
                gslug = appid_map[aid]
                plat = "Steam"
            elif aid.isdigit():
                info = resolve_steam_appid(aid, steam_cache)
                name_en = info.get("name_en") or info.get("name_zh") or f"Steam App {aid}"
                name_zh = info.get("name_zh") or name_en
                gslug = slugify(name_en)
                while gslug in games_cfg and appid_map.get(aid) != gslug:
                    gslug = f"{gslug}-{aid}"
                appid_map[aid] = gslug
                games_cfg[gslug] = {
                    "name_zh": name_zh,
                    "name_en": name_en,
                    "genre": guess_genre_from_steam(info.get("genres_en", [])),
                    "platform": "Steam",
                    "tags": info.get("genres_zh", [])[:3],
                }
                plat = "Steam"
                config_dirty = True
                print(f"  [NEW Steam Cloud AppID] {aid} -> {name_zh} ({gslug})")
            else:
                continue

            for f in imgs:
                claimed_paths.add(str(f.resolve()).lower())
                candidates.append({
                    "path": f,
                    "game_slug": gslug,
                    "platform": plat,
                    "collection": "screenshot",
                    "source_id": f"steam_cloud:{aid}",
                    "priority": 88,
                })

    # 2. Extra sources
    for src in sources.get("extra_sources", []):
        gslug = src["game_slug"]
        plat = src["platform"]
        collection = src.get("collection", "screenshot")
        priority = int(src.get("priority", 100))
        files: list[Path] = []
        if "files" in src:
            for fp in src["files"]:
                p = Path(fp)
                if p.exists() and p.is_file():
                    files.append(p)
        else:
            base = Path(src["path"])
            if not base.exists():
                continue
            pat = src.get("glob", "*.*")
            it = base.rglob(pat) if src.get("recursive") else base.glob(pat)
            files = sorted(f for f in it if f.is_file() and f.suffix.lower() in IMG_EXTS)

        for f in files:
            claimed_paths.add(str(f.resolve()).lower())
            candidates.append({
                "path": f,
                "game_slug": gslug,
                "platform": plat,
                "collection": collection,
                "source_id": src["id"],
                "priority": priority,
            })

    # 3. Warn about newly arrived unclaimed files in Pictures/Screenshots
    pic_ss = Path(r"C:\Users\10498\Pictures\Screenshots")
    if pic_ss.exists():
        unclaimed = [
            f.name for f in sorted(pic_ss.iterdir())
            if f.is_file() and f.suffix.lower() in IMG_EXTS and str(f.resolve()).lower() not in claimed_paths
        ]
        if unclaimed:
            print(f"  [INFO] Unclaimed files in Pictures/Screenshots ({len(unclaimed)}): {unclaimed[:10]}")

    return candidates, config_dirty


def quality_rank(item: dict[str, Any]) -> tuple[int, int, int, int]:
    ext = item["path"].suffix.lower()
    lossless = 1 if ext in {".png", ".bmp"} else 0
    return (
        item["priority"],
        item["orig_w"] * item["orig_h"],
        lossless,
        item["file_size"],
    )


def inspect_candidate(cand: dict[str, Any]) -> dict[str, Any] | None:
    p: Path = cand["path"]
    try:
        st = p.stat()
        if st.st_size < 1024:
            return None
        sha = sha256_file(p)
        ts, date_str, exact_ts = parse_timestamp(p)
        with Image.open(p) as im:
            im = ImageOps.exif_transpose(im)
            w, h = im.size
            dhash = compute_dhash(im)
            # compute quick cover aesthetics score on tiny copy
            tiny = im.convert("RGB").resize((64, 36), Image.Resampling.BILINEAR)
            stat = ImageStat.Stat(tiny)
            mean_lum = sum(stat.mean) / 3.0
            std_lum = sum(stat.stddev) / 3.0
            # Penalize very dark (<28) or nearly pure white (>238) or flat frames
            lum_penalty = 0.0
            if mean_lum < 28:
                lum_penalty = (28 - mean_lum) * 2.0
            elif mean_lum > 235:
                lum_penalty = (mean_lum - 235) * 2.0
            aspect = w / h if h else 1.0
            aspect_bonus = 20.0 if 1.55 <= aspect <= 1.9 else 0.0
            cover_score = std_lum + aspect_bonus + min(w, 2560) / 256.0 - lum_penalty
        out = dict(cand)
        out.update({
            "id": sha[:12],
            "sha256": sha,
            "file_size": st.st_size,
            "orig_w": w,
            "orig_h": h,
            "ts": ts,
            "date": date_str,
            "exact_ts": exact_ts,
            "dhash": dhash,
            "cover_score": round(cover_score, 2),
        })
        return out
    except Exception as e:
        print(f"  [ERR] Failed inspecting {p}: {e}")
        return None


def deduplicate(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Conservative deduplication: zero false positives on same-UI/same-garage screenshots."""
    items_sorted = sorted(items, key=quality_rank, reverse=True)
    kept: list[dict[str, Any]] = []
    seen_sha: set[str] = set()
    by_game_col: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    dropped = 0

    for it in items_sorted:
        if it["sha256"] in seen_sha:
            dropped += 1
            continue

        key = (it["game_slug"], it["collection"])
        is_dup = False
        aspect = it["orig_w"] / it["orig_h"] if it["orig_h"] else 1.0

        for prev in by_game_col[key]:
            # Only cross-source visual dedup (never collapse two distinct files from the same source unless exact SHA-256)
            same_dir = it["path"].parent.resolve() == prev["path"].parent.resolve()
            if same_dir:
                continue
            dist = hamming(it["dhash"], prev["dhash"])
            # Cross-launcher exact-moment capture duplicate (e.g. Steam + Ubisoft Connect / Potion Craft / Shelldiver)
            if it["exact_ts"] and prev["exact_ts"] and abs(it["ts"] - prev["ts"]) <= 2.5 and dist <= 6:
                is_dup = True
                break
            # Cross-folder identical image re-save (e.g. OneDrive vs Pictures/Screenshots)
            prev_aspect = prev["orig_w"] / prev["orig_h"] if prev["orig_h"] else 1.0
            if dist == 0 and abs(aspect - prev_aspect) <= 0.01:
                is_dup = True
                break

        if is_dup:
            dropped += 1
            continue

        seen_sha.add(it["sha256"])
        kept.append(it)
        by_game_col[key].append(it)

    return kept, dropped


def convert_one(it: dict[str, Any]) -> tuple[str, bool, int, int]:
    """Convert single screenshot to thumb & full WebP. Returns (id, newly_created, thumb_bytes, full_bytes)."""
    gslug = it["game_slug"]
    sid = it["id"]
    thumb_path = THUMBS_DIR / gslug / f"{sid}.webp"
    full_path = FULL_DIR / gslug / f"{sid}.webp"
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    full_path.parent.mkdir(parents=True, exist_ok=True)

    need_thumb = not thumb_path.exists()
    need_full = not full_path.exists()
    if not need_thumb and not need_full:
        return sid, False, thumb_path.stat().st_size, full_path.stat().st_size

    with Image.open(it["path"]) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGB")
        elif im.mode == "RGBA":
            bg = Image.new("RGB", im.size, (12, 13, 16))
            bg.paste(im, mask=im.split()[-1])
            im = bg

        if need_full:
            w, h = im.size
            long_edge = max(w, h)
            if long_edge > FULL_MAX_EDGE:
                scale = FULL_MAX_EDGE / long_edge
                fw, fh = max(1, round(w * scale)), max(1, round(h * scale))
                fim = im.resize((fw, fh), Image.Resampling.LANCZOS)
            else:
                fim = im
            fim.save(full_path, "WEBP", quality=82, method=4)

        if need_thumb:
            w, h = im.size
            if w > THUMB_MAX_W:
                th = max(1, round(h * (THUMB_MAX_W / w)))
                tim = im.resize((THUMB_MAX_W, th), Image.Resampling.LANCZOS)
            else:
                tim = im
            tim.save(thumb_path, "WEBP", quality=76, method=4)

    return sid, True, thumb_path.stat().st_size, full_path.stat().st_size


def generate_cover(gslug: str, best_item: dict[str, Any]) -> bool:
    cover_path = COVERS_DIR / f"{gslug}.webp"
    cover_path.parent.mkdir(parents=True, exist_ok=True)
    # Regenerate cover only if missing or if manifest changed? Keep stable unless missing.
    if cover_path.exists():
        return False
    with Image.open(best_item["path"]) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode != "RGB":
            im = im.convert("RGB")
        # Smart center-crop to 16:9
        w, h = im.size
        target_ratio = COVER_W / COVER_H
        cur_ratio = w / h if h else target_ratio
        if cur_ratio > target_ratio:
            new_w = round(h * target_ratio)
            left = (w - new_w) // 2
            im = im.crop((left, 0, left + new_w, h))
        elif cur_ratio < target_ratio:
            new_h = round(w / target_ratio)
            top = (h - new_h) // 2
            im = im.crop((0, top, w, top + new_h))
        if im.size != (COVER_W, COVER_H):
            im = im.resize((COVER_W, COVER_H), Image.Resampling.LANCZOS)
        im.save(cover_path, "WEBP", quality=82, method=4)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync game screenshots into WebP gallery manifest")
    parser.add_argument("--dry-run", action="store_true", help="Scan and report without writing assets")
    parser.add_argument("--workers", type=int, default=8, help="Parallel worker threads")
    parser.add_argument("--prune", action="store_true", help="Remove orphaned WebP files no longer in manifest")
    args = parser.parse_args()

    t0 = time.time()
    sources = load_json(SOURCES_PATH)
    config = load_json(CONFIG_PATH)
    steam_cache = load_json(STEAM_CACHE_PATH, {})

    print("1/4 Scanning configured drives and sources...")
    candidates, config_dirty = collect_candidates(sources, config, steam_cache)
    print(f"    Found {len(candidates)} candidate image files.")

    print("2/4 Inspecting metadata & hashes...")
    inspected: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(inspect_candidate, c) for c in candidates]
        for fut in as_completed(futs):
            res = fut.result()
            if res is not None:
                inspected.append(res)

    kept, dropped = deduplicate(inspected)
    print(f"    Kept {len(kept)} unique items (deduplicated {dropped} duplicates).")

    # Sort deterministically: newest first
    kept.sort(key=lambda x: (x["ts"], x["id"]), reverse=True)

    # Stats preview
    games_cfg = config["games"]
    shots_by_game: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in kept:
        shots_by_game[it["game_slug"]].append(it)

    if config_dirty and not args.dry_run:
        save_json(CONFIG_PATH, config)

    genre_counts = Counter()
    col_counts = Counter()
    for it in kept:
        ginfo = games_cfg.get(it["game_slug"], {})
        genre_counts[ginfo.get("genre", "action-adventure")] += 1
        col_counts[it["collection"]] += 1

    print(f"    Games: {len(shots_by_game)} | Collections: {dict(col_counts)}")
    print(f"    Shots per genre: {dict(genre_counts)}")

    if args.dry_run:
        print("Dry run finished. No assets written.")
        return 0

    print(f"3/4 Converting WebP assets ({args.workers} threads, skipping existing)...")
    newly_converted = 0
    total_thumb_b = 0
    total_full_b = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(convert_one, it) for it in kept]
        for i, fut in enumerate(as_completed(futs), 1):
            sid, created, tb, fb = fut.result()
            if created:
                newly_converted += 1
            total_thumb_b += tb
            total_full_b += fb
            if i % 300 == 0 or i == len(kept):
                print(f"    processed {i}/{len(kept)} (new: {newly_converted})")

    # Generate game covers
    new_covers = 0
    game_entries = []
    for gslug, gshots in shots_by_game.items():
        ginfo = games_cfg.get(gslug, {
            "name_zh": gslug,
            "name_en": gslug,
            "genre": "action-adventure",
            "platform": "Steam",
            "tags": [],
        })
        # Pick best screenshot as cover (honors manual cover_shot override in games_config.json)
        ss_only = [s for s in gshots if s["collection"] == "screenshot"]
        pool = ss_only if ss_only else gshots
        override_id = ginfo.get("cover_shot")
        override_match = next((s for s in gshots if s["id"] == override_id), None) if override_id else None
        best = override_match if override_match else max(pool, key=lambda s: s["cover_score"])
        if generate_cover(gslug, best):
            new_covers += 1

        dates = [s["date"][:10] for s in gshots]
        plats = sorted({s["platform"] for s in gshots})
        cols = sorted({s["collection"] for s in gshots})
        game_entries.append({
            "slug": gslug,
            "name_zh": ginfo["name_zh"],
            "name_en": ginfo["name_en"],
            "genre": ginfo["genre"],
            "platform": ginfo.get("platform", " / ".join(plats)),
            "platforms": plats,
            "collections": cols,
            "tags": ginfo.get("tags", []),
            "count": len(gshots),
            "hd_count": len(ss_only),
            "first_date": min(dates),
            "last_date": max(dates),
            "cover": f"assets/covers/{gslug}.webp",
        })

    game_entries.sort(key=lambda g: (-g["count"], g["name_zh"]))

    # Optional prune
    if args.prune:
        valid_thumbs = {f"{it['game_slug']}/{it['id']}.webp" for it in kept}
        valid_covers = {f"{g['slug']}.webp" for g in game_entries}
        pruned = 0
        for folder, valid in [(THUMBS_DIR, valid_thumbs), (FULL_DIR, valid_thumbs)]:
            if folder.exists():
                for p in list(folder.rglob("*.webp")):
                    rel = p.relative_to(folder).as_posix()
                    if rel not in valid:
                        p.unlink()
                        pruned += 1
        if COVERS_DIR.exists():
            for p in list(COVERS_DIR.glob("*.webp")):
                if p.name not in valid_covers:
                    p.unlink()
                    pruned += 1
        if pruned:
            print(f"    Pruned {pruned} orphaned asset files.")

    print("4/4 Writing data/library.json...")
    shot_entries = []
    for it in kept:
        # Store compact objects so browser loads super fast
        shot_entries.append({
            "id": it["id"],
            "g": it["game_slug"],
            "d": it["date"][:16],          # YYYY-MM-DD HH:MM
            "w": it["orig_w"],
            "h": it["orig_h"],
            "p": it["platform"],
            "c": it["collection"],
            "t": f"assets/thumbs/{it['game_slug']}/{it['id']}.webp",
            "f": f"assets/full/{it['game_slug']}/{it['id']}.webp",
        })

    all_platforms = sorted({it["platform"] for it in kept})
    cover_bytes = sum(p.stat().st_size for p in COVERS_DIR.glob("*.webp")) if COVERS_DIR.exists() else 0
    all_dates = [s["date"][:10] for s in kept]

    # Pick up to 8 hero backdrop candidates from rich HD games
    hero_candidates = []
    featured_slugs = [
        "uncharted-legacy-of-thieves",
        "forza-horizon-5",
        "persona-5-royal",
        "octopath-traveler",
        "red-dead-redemption-2",
        "monument-valley",
        "dragon-quest-xi-s",
        "ori-and-the-will-of-the-wisps",
    ]
    for fslug in featured_slugs:
        gshots = [s for s in shots_by_game.get(fslug, []) if s["collection"] == "screenshot" and s["orig_w"] >= 1920]
        if gshots:
            override_id = games_cfg.get(fslug, {}).get("cover_shot")
            override_match = next((s for s in gshots if s["id"] == override_id), None) if override_id else None
            best = override_match if override_match else max(gshots, key=lambda s: s["cover_score"])
            hero_candidates.append({
                "g": fslug,
                "name": games_cfg[fslug]["name_zh"],
                "f": f"assets/full/{fslug}/{best['id']}.webp",
            })

    manifest = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "stats": {
            "total_shots": len(kept),
            "hd_shots": col_counts.get("screenshot", 0),
            "total_games": len(game_entries),
            "total_genres": len({g["genre"] for g in game_entries}),
            "total_platforms": len(all_platforms),
            "earliest_date": min(all_dates) if all_dates else "",
            "latest_date": max(all_dates) if all_dates else "",
            "assets_mb": round((total_thumb_b + total_full_b + cover_bytes) / 1024 / 1024, 1),
        },
        "hero": hero_candidates,
        "genres": config["genres"],
        "collections": config["collections"],
        "platforms": all_platforms,
        "games": game_entries,
        "shots": shot_entries,
    }
    save_json(LIBRARY_PATH, manifest, indent=None)

    dt = time.time() - t0
    print(f"\nDONE in {dt:.1f}s!")
    print(f"  Games        : {len(game_entries)}")
    print(f"  Shots kept   : {len(kept)} (new converted: {newly_converted}, dedup dropped: {dropped})")
    print(f"  New covers   : {new_covers}")
    print(f"  Assets size  : {manifest['stats']['assets_mb']} MB (thumbs {total_thumb_b/1024/1024:.1f} MB + full {total_full_b/1024/1024:.1f} MB + covers {cover_bytes/1024/1024:.1f} MB)")
    print(f"  Manifest     : {LIBRARY_PATH.stat().st_size/1024:.1f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
