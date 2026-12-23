import cubiomespi as cb
import ctypes
import math
import multiprocessing as mp
import os
import random
import re
import signal
import sys
import time

# === ADJUSTABLE VARIABLES ===
TARGET_SEEDS = 30
WORDLIST_PATH = "eff_diceware_words.txt"  # 7,776 EFF Diceware passphrase words
MISSED_WORDS_PATH = "missed_words.txt"  # Remembers rejected words to skip on future runs
SEARCH_RADIUS = 3000
COARSE_STEP = 512              # Ultra-fast pre-filter grid (144 checks instead of 576)
FAST_STEP = 256                # Fast scan resolution (runs only on seeds that pass COARSE_STEP)
GRID_STEP = 128                # Deep scan resolution (Used only for winning seeds)

MIN_UNIQUE_VILLAGE_BIOMES = 1
MIN_TOTAL_VILLAGES = 2

MAX_DESERT_SNOW_DISTANCE = 1250
SPAWN_PATH_TOLERANCE = 2000

SCREENSHOT_DIR = "screenshots"
HEADED_BROWSER = True
FIRST_LOAD_WAIT_MS = 60000     # Wait on first seed so you can toggle Chunkbase icons
MAP_RENDER_WAIT_MS = 20000      # Extra wait after map container is visible so canvas finishes drawing
CHUNKBASE_MAP_SELECTOR = (
    r"#main > article > div > div > astro-island > div > "
    r"div.\@container.\[html\.theater-map_\&\]\:mx-\[calc\(-1_\*_var\(--box-gutter\)\)\]."
    r"\[html\.theater-map_\&\]\:w-\[calc\(100\%_\+_2_\*_var\(--box-gutter\)\)\]."
    r"\[\@media_all_and_\(max-width\:500px\)\]\:\[html\.theater-map_\&\]\:mx-\[-16px\]."
    r"\[\@media_all_and_\(max-width\:500px\)\]\:\[html\.theater-map_\&\]\:w-\[calc\(100\%_\+_32px\)\]"
)

VILLAGE_BIOMES = {
    "Plains": {1, 177}, 
    "Desert": {2},      
    "Taiga": {5},       
    "Snowy": {12},      
    "Savanna": {35}     
}

AREA_PER_POINT = GRID_STEP ** 2

# Precomputed constants & bound C function (avoids ctypes wrapper allocations per lookup)
_MC_VERSION = int(cb.MCVersion.MC_1_20)
_OVERWORLD_DIM = int(cb.Dimension.DIM_OVERWORLD)
_GET_BIOME_AT = cb.lib.INTERFACE_getBiomeAt
_GET_BIOME_AT.restype = ctypes.c_int
_GET_BIOME_AT.argtypes = [
    ctypes.c_int,
    ctypes.c_uint64,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
]

_COARSE_COORDS = tuple(
    (x, z)
    for x in range(-SEARCH_RADIUS, SEARCH_RADIUS, COARSE_STEP)
    for z in range(-SEARCH_RADIUS, SEARCH_RADIUS, COARSE_STEP)
)
_FAST_COORDS = tuple(
    (x, z)
    for x in range(-SEARCH_RADIUS, SEARCH_RADIUS, FAST_STEP)
    for z in range(-SEARCH_RADIUS, SEARCH_RADIUS, FAST_STEP)
)
_DEEP_COORDS = tuple(
    (x, z)
    for x in range(-SEARCH_RADIUS, SEARCH_RADIUS, GRID_STEP)
    for z in range(-SEARCH_RADIUS, SEARCH_RADIUS, GRID_STEP)
)
_MAX_DIST_SQ = MAX_DESERT_SNOW_DISTANCE ** 2
_COARSE_MAX_DIST_SQ = (MAX_DESERT_SNOW_DISTANCE + COARSE_STEP) ** 2

def load_missed_words(path=MISSED_WORDS_PATH):
    if not os.path.exists(path):
        return set()
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return {line.strip() for line in f if line.strip()}

def java_string_hashcode(s):
    """Replicates Java's String.hashCode() used by Minecraft for text seeds."""
    h = 0
    for ch in s:
        h = (31 * h + ord(ch)) & 0xFFFFFFFF
    if h & 0x80000000:
        h -= 0x100000000
    return h

def load_wordlist(path=WORDLIST_PATH):
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"Wordlist '{path}' not found. Export one from Kali WSL or place a words.txt next to a.py."
        )
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        words = [line.strip() for line in f if line.strip()]
    random.shuffle(words)
    return words

def safe_filename(text):
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", text)[:60] or "seed"

def make_progress_bar(ratio, width=10):
    ratio = max(0.0, min(1.0, ratio))
    filled = int(round(ratio * width))
    return f"[{'#' * filled}{'-' * (width - filled)}] {int(ratio * 100):3d}%"

SHOW_EVERY_WORD_LINE = False   # False = MISS/FAR update in place; NEAR & MATCH always stay on screen

def get_distance(p1, p2):
    return math.sqrt((p1[0] - p2[0])**2 + (p1[1] - p2[1])**2)

def check_seed(item):
    seed_text, seed = item
    useed = seed & 0xFFFFFFFFFFFFFFFF
    get_biome = _GET_BIOME_AT
    ver = _MC_VERSION
    dim = _OVERWORLD_DIM

    # ==========================================
    # PHASE 0: COARSE PRE-FILTER (Step 512)
    # ==========================================
    desert_c = []
    snowy_c = []
    for x, z in _COARSE_COORDS:
        b_id = get_biome(ver, useed, dim, x, 64, z)
        if b_id == 2:
            desert_c.append((x, z))
        elif b_id == 12:
            snowy_c.append((x, z))

    if not desert_c or not snowy_c:
        if not desert_c and not snowy_c:
            reason = "no desert/snow"
        elif not desert_c:
            reason = "no desert"
        else:
            reason = "no snow"
        return ("MISS", seed_text, seed, reason, None, 0, 0)

    min_d2_c = 10**18
    for dx0, dz0 in desert_c:
        for sx0, sz0 in snowy_c:
            dx = dx0 - sx0
            dz = dz0 - sz0
            d2 = dx * dx + dz * dz
            if d2 < min_d2_c:
                min_d2_c = d2

    if min_d2_c > _COARSE_MAX_DIST_SQ:
        return ("FAR", seed_text, seed, "dist", math.sqrt(min_d2_c), 0, 0)

    # ==========================================
    # PHASE 1: FAST ELIMINATION (Step 256)
    # ==========================================
    desert_points_fast = []
    snowy_points_fast = []
    for x, z in _FAST_COORDS:
        b_id = get_biome(ver, useed, dim, x, 64, z)
        if b_id == 2:
            desert_points_fast.append((x, z))
        elif b_id == 12:
            snowy_points_fast.append((x, z))

    if not desert_points_fast or not snowy_points_fast:
        if not desert_points_fast and not snowy_points_fast:
            reason = "no desert/snow"
        elif not desert_points_fast:
            reason = "no desert"
        else:
            reason = "no snow"
        return ("MISS", seed_text, seed, reason, None, 0, 0)

    min_dist_sq = 10**18
    best_d = None
    best_s = None
    for d in desert_points_fast:
        dx0, dz0 = d
        for s in snowy_points_fast:
            dx = dx0 - s[0]
            dz = dz0 - s[1]
            d2 = dx * dx + dz * dz
            if d2 < min_dist_sq:
                min_dist_sq = d2
                best_d = d
                best_s = s

    if min_dist_sq > _MAX_DIST_SQ or best_d is None:
        return ("FAR", seed_text, seed, "dist", math.sqrt(min_dist_sq), 0, 0)

    min_dist = math.sqrt(min_dist_sq)
    g = cb.Generator(cb.MCVersion.MC_1_20, seed, cb.Dimension.DIM_OVERWORLD)

    # ==========================================
    # PHASE 2: TARGETED VILLAGE SEARCH
    # ==========================================
    spawn_in_between = False
    if get_distance(best_d, (0,0)) + get_distance((0,0), best_s) <= min_dist + SPAWN_PATH_TOLERANCE:
        spawn_in_between = True

    found_types = set()
    total_villages = 0
    
    midpoint = ((best_d[0] + best_s[0]) / 2, (best_d[1] + best_s[1]) / 2)
    village_search_radius = (min_dist / 2) + 100 
    
    # Calculate only the specific regions that overlap our Desert-to-Snow path
    min_rx = int((midpoint[0] - village_search_radius) // 512) - 1
    max_rx = int((midpoint[0] + village_search_radius) // 512) + 1
    min_rz = int((midpoint[1] - village_search_radius) // 512) - 1
    max_rz = int((midpoint[1] + village_search_radius) // 512) + 1
    
    for rx in range(min_rx, max_rx + 1):
        for rz in range(min_rz, max_rz + 1):
            pos = cb.get_structure_pos(cb.Structure.Village, g, rx, rz)
            if pos:
                x, z = pos
                if get_distance((x, z), midpoint) <= village_search_radius:
                    if cb.is_viable_structure_pos(cb.Structure.Village, g, x, z):
                        total_villages += 1
                        biome_id = int(cb.get_biome_at(g, x, 64, z))
                        for v_type, valid_ids in VILLAGE_BIOMES.items():
                            if biome_id in valid_ids:
                                found_types.add(v_type)
                                break
                                
    if len(found_types) < MIN_UNIQUE_VILLAGE_BIOMES or total_villages < MIN_TOTAL_VILLAGES:
        return ("NEAR", seed_text, seed, "villages", min_dist, total_villages, len(found_types))

    # ==========================================
    # PHASE 3: DEEP SCAN (Only runs on winners)
    # ==========================================
    # At this point, the seed is virtually guaranteed to be a winner. 
    # NOW we spend the CPU time to accurately measure the biomes.
    counts = {
        "savanna": 0, "plains": 0, "taiga": 0, 
        "mushroom": 0, "old_growth": 0, "stony_peaks": 0, "pale_garden": 0
    }
    
    exact_desert_pts = 0
    exact_snow_pts = 0
    swamp_points = 0
    
    for x, z in _DEEP_COORDS:
        b_id = get_biome(ver, useed, dim, x, 64, z)
        if b_id == 2: exact_desert_pts += 1
        elif b_id == 12: exact_snow_pts += 1
        elif b_id in {6, 71}: swamp_points += 1
        elif b_id in {35, 36}: counts["savanna"] += 1
        elif b_id in {1, 177}: counts["plains"] += 1
        elif b_id in {5, 133}: counts["taiga"] += 1
        elif b_id in {14, 15}: counts["mushroom"] += 1
        elif b_id in {32, 33}: counts["old_growth"] += 1
        elif b_id == 76: counts["stony_peaks"] += 1
        elif b_id == 999: counts["pale_garden"] += 1

    # Mansion Search (Full map)
    has_mansion = False
    region_range = (SEARCH_RADIUS // 512) + 1
    for rx in range(-region_range, region_range + 1):
        for rz in range(-region_range, region_range + 1):
            pos = cb.get_structure_pos(cb.Structure.Mansion, g, rx, rz)
            if pos:
                x, z = pos
                if abs(x) <= SEARCH_RADIUS and abs(z) <= SEARCH_RADIUS:
                    if cb.is_viable_structure_pos(cb.Structure.Mansion, g, x, z):
                        has_mansion = True
                        break
        if has_mansion: break

    # Compile Final Data
    sizes = {
        "desert": exact_desert_pts * AREA_PER_POINT,
        "snow": exact_snow_pts * AREA_PER_POINT,
        "swamp": swamp_points * AREA_PER_POINT,
        "savanna": counts["savanna"] * AREA_PER_POINT,
        "plains": counts["plains"] * AREA_PER_POINT,
        "taiga": counts["taiga"] * AREA_PER_POINT,
        "mushroom": counts["mushroom"] * AREA_PER_POINT,
        "old_growth": counts["old_growth"] * AREA_PER_POINT,
        "stony_peaks": counts["stony_peaks"] * AREA_PER_POINT,
        "pale_garden": counts["pale_garden"] * AREA_PER_POINT
    }
    
    plus_points = sum([
        1 if has_mansion else 0,
        1 if counts["mushroom"] > 0 else 0,
        1 if counts["old_growth"] > 0 else 0,
        1 if counts["stony_peaks"] > 0 else 0,
        1 if counts["pale_garden"] > 0 else 0
    ])
    
    if spawn_in_between:
        plus_points += 5

    return ("MATCH", (seed_text, seed, total_villages, len(found_types), min_dist, plus_points, sizes, has_mansion, spawn_in_between))

def init_worker():
    """Ignore SIGINT in workers (so main handles Ctrl+C cleanly) and lower CPU priority."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if os.name == "nt":
        try:
            BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ctypes.windll.kernel32.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS)
        except Exception:
            pass
    else:
        try:
            os.nice(10)
        except Exception:
            pass

def capture_chunkbase_screenshots(ranked_seeds, output_dir=SCREENSHOT_DIR):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            "\n[!] Playwright is not installed. Skipping screenshots.\n"
            "    Install it with: pip install playwright && playwright install chromium"
        )
        return

    os.makedirs(output_dir, exist_ok=True)
    print(f"\n📸 Capturing {len(ranked_seeds)} Chunkbase screenshots into '{output_dir}/'...")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not HEADED_BROWSER)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        try:
            for i, result in enumerate(ranked_seeds, 1):
                seed_text, seed = result[0], result[1]
                url = f"https://chunkbase.com/apps/seed-map#seed={seed}&platform=bedrock_26_70&dimension=overworld&view=biomes.hillshade&x=-135&z=-56&zoom=0.45"
                out_path = os.path.join(output_dir, f"{i:02d}_{safe_filename(seed_text)}.png")

                try:
                    print(f"  [{i:02d}/{len(ranked_seeds)}] {seed_text} ({seed}) -> {url}")
                    page.goto(url, wait_until="domcontentloaded", timeout=60000)

                    map_el = page.locator(CHUNKBASE_MAP_SELECTOR).first
                    map_el.wait_for(state="visible", timeout=30000)
                    map_el.scroll_into_view_if_needed()
                    if i == 1:
                        print(f"       First load: waiting {FIRST_LOAD_WAIT_MS // 1000}s so you can click icons/features...")
                        page.wait_for_timeout(FIRST_LOAD_WAIT_MS)
                    else:
                        page.wait_for_timeout(MAP_RENDER_WAIT_MS)

                    map_el.screenshot(path=out_path)
                    print(f"       Saved -> {out_path}")
                except Exception as e:
                    print(f"       [!] Failed for seed '{seed_text}' ({seed}): {e}")
        except KeyboardInterrupt:
            print("\n[!] Ctrl+C received during screenshots. Closing browser...")
        finally:
            browser.close()

    print(f"✅ Screenshots saved in {os.path.abspath(output_dir)}")

def main():
    all_words = load_wordlist(WORDLIST_PATH)
    missed_words = load_missed_words(MISSED_WORDS_PATH)
    words = [w for w in all_words if w not in missed_words]
    skipped_count = len(all_words) - len(words)

    total_cores = mp.cpu_count()
    reserve_cores = 2 if total_cores > 4 else 1
    cores = max(1, total_cores - reserve_cores)
    print(f"Loaded {len(all_words):,} words from '{WORDLIST_PATH}' (skipped {skipped_count:,} previously missed from '{MISSED_WORDS_PATH}').")
    print(f"Remaining to test: {len(words):,} words.")
    print(f"Igniting {cores}/{total_cores} CPU cores at below-normal priority (press Ctrl+C to stop & compile)...\n")
    
    BATCH_SIZE = 2000
    found_seeds = []
    seen_numeric_seeds = set()
    interrupted = False
    word_idx = 0
    stats = {"checked": 0, "miss": 0, "far": 0, "near": 0}
    start_time = time.perf_counter()
    last_draw = 0.0
    pending_missed = []
    
    missed_file = open(MISSED_WORDS_PATH, "a", encoding="utf-8")
    pool = mp.Pool(processes=cores, initializer=init_worker)
    try:
        while len(found_seeds) < TARGET_SEEDS and word_idx < len(words):
            batch_words = words[word_idx:word_idx + BATCH_SIZE]
            word_idx += len(batch_words)
            seeds_to_check = [(w, java_string_hashcode(w)) for w in batch_words]
            
            for outcome in pool.imap_unordered(check_seed, seeds_to_check, chunksize=100):
                status = outcome[0]
                stats["checked"] += 1
                now = time.perf_counter()
                elapsed = max(now - start_time, 1e-6)
                rate = stats["checked"] / elapsed

                if status == "MISS":
                    _, seed_text, seed, reason, _, _, _ = outcome
                    stats["miss"] += 1
                    pending_missed.append(seed_text)
                    if SHOW_EVERY_WORD_LINE or (now - last_draw >= 0.05):
                        last_draw = now
                        bar = make_progress_bar(0.05)
                        counts_str = (
                            f"({stats['checked']} chk | {rate:.0f}/s | {stats['miss']} miss | "
                            f"{stats['far']} far | {stats['near']} near | {len(found_seeds)}/{TARGET_SEEDS} ok)"
                        )
                        line = f"[MISS] {bar} {seed_text:<18} | {reason:<15} {counts_str}"
                        sys.stdout.write(f"\033[K{line}" + ("\n" if SHOW_EVERY_WORD_LINE else "\r"))
                        sys.stdout.flush()

                elif status == "FAR":
                    _, seed_text, seed, _, min_dist, _, _ = outcome
                    stats["far"] += 1
                    pending_missed.append(seed_text)
                    if SHOW_EVERY_WORD_LINE or (now - last_draw >= 0.05):
                        last_draw = now
                        ratio = 0.65 * (MAX_DESERT_SNOW_DISTANCE / max(min_dist, 1.0))
                        bar = make_progress_bar(ratio)
                        extra = int(min_dist - MAX_DESERT_SNOW_DISTANCE)
                        counts_str = (
                            f"({stats['checked']} chk | {rate:.0f}/s | {stats['miss']} miss | "
                            f"{stats['far']} far | {stats['near']} near | {len(found_seeds)}/{TARGET_SEEDS} ok)"
                        )
                        line = f"[FAR ] {bar} {seed_text:<18} | d:{int(min_dist):<4} (+{extra:<4}) {counts_str}"
                        sys.stdout.write(f"\033[K{line}" + ("\n" if SHOW_EVERY_WORD_LINE else "\r"))
                        sys.stdout.flush()

                elif status == "NEAR":
                    _, seed_text, seed, _, min_dist, total_villages, unique_count = outcome
                    stats["near"] += 1
                    pending_missed.append(seed_text)
                    vil_score = min(1.0, total_villages / max(1, MIN_TOTAL_VILLAGES))
                    bio_score = min(1.0, unique_count / max(1, MIN_UNIQUE_VILLAGE_BIOMES))
                    ratio = 0.70 + 0.25 * ((vil_score + bio_score) / 2.0)
                    bar = make_progress_bar(ratio)
                    sys.stdout.write(
                        f"\033[K[NEAR] {bar} {seed_text:<18} | d:{int(min_dist):<4} "
                        f"vil:{total_villages}/{MIN_TOTAL_VILLAGES} bio:{unique_count}/{MIN_UNIQUE_VILLAGE_BIOMES}\n"
                    )
                    sys.stdout.flush()

                elif status == "MATCH":
                    result = outcome[1]
                    seed_text, seed, total_villages, unique_count, min_dist, plus_points, sizes, has_mansion, spawn_in_between = result
                    
                    if seed not in seen_numeric_seeds:
                        seen_numeric_seeds.add(seed)
                        found_seeds.append(result)
                        spawn_tag = "[Spawn Between!]" if spawn_in_between else ""
                        bar = make_progress_bar(1.0)
                        sys.stdout.write(
                            f"\033[K[PASS] {bar} {seed_text:<18} | d:{int(min_dist):<4} "
                            f"vil:{total_villages:<2} bio:{unique_count} bonus:{plus_points} {spawn_tag} "
                            f"({len(found_seeds)}/{TARGET_SEEDS})\n"
                        )
                        sys.stdout.flush()
                        
                    if len(found_seeds) >= TARGET_SEEDS:
                        break

                if len(pending_missed) >= 100:
                    missed_file.write("\n".join(pending_missed) + "\n")
                    missed_file.flush()
                    pending_missed.clear()
    except KeyboardInterrupt:
        interrupted = True
        print(f"\n\n[!] Ctrl+C received! Stopping workers and compiling {len(found_seeds)} seeds found so far...")
    finally:
        if pending_missed:
            missed_file.write("\n".join(pending_missed) + "\n")
            missed_file.flush()
            pending_missed.clear()
        missed_file.close()
        pool.terminate()
        pool.join()

    total_elapsed = max(time.perf_counter() - start_time, 1e-6)
    print(
        f"\nSummary: checked {stats['checked']:,} words in {total_elapsed:.1f}s ({stats['checked']/total_elapsed:.1f}/s) | "
        f"{stats['miss']:,} miss | {stats['far']:,} far | {stats['near']:,} near | {len(found_seeds)} matched.\n"
        f"Saved newly rejected words to '{MISSED_WORDS_PATH}'."
    )

    if not found_seeds:
        print("\nNo matching seeds were found. Nothing to save.")
        return

    # === RANKING SYSTEM ===
    ranked_seeds = sorted(found_seeds, key=lambda x: (x[4], -x[2], -x[5], -x[3]))

    status = "INTERRUPTED - PARTIAL RESULTS" if interrupted else f"TOP {len(ranked_seeds)} SEEDS"
    print("\n\n" + "="*80)
    print(f"🏆 {status} ({len(ranked_seeds)} FOUND) SAVED TO SQL 🏆")
    print("="*80)
    
    wordlist_stem = safe_filename(os.path.splitext(os.path.basename(WORDLIST_PATH))[0])
    sql_filename = f"seeds_{wordlist_stem}.sql"
    suffix = 2
    while os.path.exists(sql_filename):
        sql_filename = f"seeds_{wordlist_stem}_{suffix}.sql"
        suffix += 1
    with open(sql_filename, "w", encoding="utf-8") as f:
        f.write("CREATE TABLE IF NOT EXISTS best_seeds (\n")
        f.write("    rank INT,\n")
        f.write("    seed_text TEXT,\n")
        f.write("    seed BIGINT,\n")
        f.write("    desert_to_snow_dist INT,\n")
        f.write("    villages INT,\n")
        f.write("    unique_villages INT,\n")
        f.write("    bonus_points INT,\n")
        f.write("    spawn_in_between BOOLEAN,\n")
        f.write("    has_mansion BOOLEAN,\n")
        f.write("    desert_area INT,\n")
        f.write("    snow_area INT,\n")
        f.write("    swamp_area INT,\n")
        f.write("    savanna_area INT,\n")
        f.write("    plains_area INT,\n")
        f.write("    taiga_area INT,\n")
        f.write("    mushroom_area INT,\n")
        f.write("    old_growth_area INT,\n")
        f.write("    stony_peaks_area INT,\n")
        f.write("    pale_garden_area INT,\n")
        f.write("    chunkbase_url TEXT\n")
        f.write(");\n\n")

        for i, (seed_text, seed, total_villages, unique_count, min_dist, plus_points, sz, has_mansion, spawn_in_between) in enumerate(ranked_seeds, 1):
            url = f"https://chunkbase.com/apps/seed-map#seed={seed}&platform=bedrock_26_70&dimension=overworld&view=biomes.hillshade&x=-135&z=-56&zoom=0.45"
            escaped_text = seed_text.replace("'", "''")
            
            print(f"#{i:02d} {seed_text:<20} | d: {int(min_dist):<4} | v: {total_villages:<2} | {url}")
            
            f.write(f"INSERT INTO best_seeds VALUES ({i}, '{escaped_text}', {seed}, {int(min_dist)}, {total_villages}, {unique_count}, {plus_points}, {spawn_in_between}, {has_mansion}, ")
            f.write(f"{sz['desert']}, {sz['snow']}, {sz['swamp']}, {sz['savanna']}, {sz['plains']}, {sz['taiga']}, ")
            f.write(f"{sz['mushroom']}, {sz['old_growth']}, {sz['stony_peaks']}, {sz['pale_garden']}, '{url}');\n")

    print("="*80)
    print(f"✅ Data successfully saved to {os.path.abspath(sql_filename)}")

    capture_chunkbase_screenshots(ranked_seeds)

if __name__ == "__main__":
    main()