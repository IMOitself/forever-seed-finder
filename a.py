import ctypes
import math
import multiprocessing as mp
import os
import random
import re
import signal
import sys
import time
import zlib
import struct

# === ADJUSTABLE VARIABLES ===
HERE = os.path.dirname(os.path.abspath(__file__))
TARGET_SEEDS = 64
WORDLIST_PATHS = [
    os.path.join(HERE, name) for name in (
        "words.txt",
        "pokemon_words.txt",
        "cities_words.txt",
        "eff_diceware_words.txt",
        "english_alpha_words.txt",
        "japanese_romaji_words.txt",
        "japanese_animanga_romaji.txt",
        "surnames_words.txt",
    )
]
WORDLIST_PATH = WORDLIST_PATHS       # Tests all wordlists above (never reads c.txt / d.txt)
# Separate from the old script's file. DELETE IT after changing any scoring setting.
MISSED_WORDS_PATH = os.path.join(HERE, "missed_words_climate.txt")
LIB_PATH = os.path.join(HERE, "seedcore.dll" if os.name == "nt" else "seedcore.so")
PLATFORM = "bedrock"                 # "bedrock" or "java" (only changes village/mansion positions)

# Search rectangle: four level-4 maps around spawn
MIN_XZ, MAX_XZ = -2112, 1983
STEP = 64                            # 64 x 64 samples
COARSE_STEP = 256                    # quick reject pass

# Climate size and closeness (blocks)
MIN_PATCH_AREA = 600 * 600           # one connected cold patch AND one hot patch must be this big
MIN_CORE_CELLS = 50                  # min actual SNOW cells in cold patch & DESERT cells in hot patch
IDEAL_PATCH_AREA = 2000 * 2000       # full size points at this area
INSIDE_DIST = 96                     # spawn counts as "inside" a zone within this distance
NEAR_DIST = 800                      # inside one zone: the other must be this close
BETWEEN_DIST = 1200                  # between: both zones must be this close
BETWEEN_MIN_ANGLE = 100              # between: degrees separating the two directions from spawn

MIN_TOTAL_VILLAGES = 3
MIN_SCORE = 85                       # recalibrated for stricter RARE_MIN_CELLS & larger IDEAL_PATCH_AREA
MIN_NEAR_SCORE = 75                  # only keep NEAR seeds with score >= this value for maps/screenshots

# Temperature / humidity bounds (vanilla values x10000)
T_SNOW_MAX = -4500                   # T0
T_COOL_MAX = -1500                   # T1
T_TEMPERATE_MAX = 2000               # T2
T_WARM_MAX = 5500                    # T3, above this is T4
H_TAIGA_MIN = 1000                   # cool + humidity H3/H4 = taiga
H_SAVANNA_MAX = -1000                # warm + humidity H0/H1 = savanna
C_LAND_MIN = -1900                   # continentalness: coast and inland only

TEMP_MAP_DIR = os.path.join(HERE, "temperature_maps")
SCREENSHOT_DIR = os.path.join(HERE, "screenshots")
README_PATH = os.path.join(HERE, "README.md")
HEADED_BROWSER = True
FIRST_LOAD_WAIT_MS = 50000     # Wait on first seed so you can toggle Chunkbase icons
MAP_RENDER_WAIT_MS = 8000     # Extra wait after map container is visible so canvas finishes drawing
CROP_LEFT = 363                # Pixels to crop from left of each screenshot
CROP_RIGHT = 347               # Pixels to crop from right of each screenshot
CROP_TOP = 88                  # Pixels to crop from top of each screenshot
CROP_BOTTOM = 65               # Pixels to crop from bottom of each screenshot
CHUNKBASE_PLATFORM = "bedrock_26_70"
CHUNKBASE_MAP_SELECTOR = (
    r"#main > article > div > div > astro-island > div > "
    r"div.\@container.\[html\.theater-map_\&\]\:mx-\[calc\(-1_\*_var\(--box-gutter\)\)\]."
    r"\[html\.theater-map_\&\]\:w-\[calc\(100\%_\+_2_\*_var\(--box-gutter\)\)\]."
    r"\[\@media_all_and_\(max-width\:500px\)\]\:\[html\.theater-map_\&\]\:mx-\[-16px\]."
    r"\[\@media_all_and_\(max-width\:500px\)\]\:\[html\.theater-map_\&\]\:w-\[calc\(100\%_\+_32px\)\]"
)
SHOW_EVERY_WORD_LINE = False   # False = MISS/FAR update in place; NEAR & MATCH stay on screen

# === CONSTANTS ===
SNOW, TAIGA, PLAINS, SAVANNA, DESERT, WATER = range(6)
ZONE_NAMES = ("snow", "taiga", "plains", "savanna", "desert")
COLD, HOT = (SNOW, TAIGA), (SAVANNA, DESERT)
SHALLOW_OCEAN_BIOMES = {0, 10, 44, 45, 46}
DEEP_OCEAN_BIOMES = {24, 48, 49, 50}
OCEAN_BIOMES = SHALLOW_OCEAN_BIOMES | DEEP_OCEAN_BIOMES

N = (MAX_XZ - MIN_XZ + 1) // STEP
COARSE_N = (MAX_XZ - MIN_XZ + 1) // COARSE_STEP
ORIGIN = MIN_XZ + STEP // 2
CENTRES = tuple((ORIGIN + (i % N) * STEP, ORIGIN + (i // N) * STEP) for i in range(N * N))
DISTS = tuple(math.hypot(x, z) for x, z in CENTRES)

# name: (biome id, points). A biome needs RARE_MIN_CELLS samples to count.
RARE_BIOMES = {
    "mushroom": (14, 8), "pale_garden": (186, 6), "cherry": (185, 4), "dappled": (188, 4),
    "dark_forest": (29, 3), "jagged_peaks": (180, 3), "frozen_peaks": (181, 3),
}
RARE_MIN_CELLS = 12

# village biome id -> (village style, climate group)
VILLAGE_BIOMES = {
    1: ("plains", "middle"), 129: ("plains", "middle"), 177: ("plains", "middle"),
    2: ("desert", "hot"), 35: ("savanna", "hot"),
    5: ("taiga", "cold"), 12: ("snowy", "cold"), 30: ("snowy", "cold"),
}

_LIB = _GEN = _GRID = _COARSE = _STRUCT = None


def load_engine():
    """Load the C library once per process."""
    global _LIB, _GEN, _GRID, _COARSE, _STRUCT
    if not os.path.exists(LIB_PATH):
        raise FileNotFoundError(f"'{LIB_PATH}' not found. Keep it in the same folder as a.py.")
    lib = ctypes.CDLL(LIB_PATH)
    lib.sc_new.restype = ctypes.c_void_p
    lib.sc_seed.argtypes = [ctypes.c_void_p, ctypes.c_int64]
    lib.sc_grid.argtypes = [ctypes.c_void_p] + [ctypes.c_int] * 5 + [ctypes.POINTER(ctypes.c_int32)]
    lib.sc_structures.restype = ctypes.c_int
    lib.sc_structures.argtypes = ([ctypes.c_void_p, ctypes.c_int64] + [ctypes.c_int] * 6
                                  + [ctypes.POINTER(ctypes.c_int32), ctypes.c_int])
    _LIB = lib
    _GEN = lib.sc_new()
    _GRID = (ctypes.c_int32 * (4 * N * N))()
    _COARSE = (ctypes.c_int32 * (4 * COARSE_N * COARSE_N))()
    _STRUCT = (ctypes.c_int32 * 600)()


def classify(t, h):
    if t < T_SNOW_MAX:
        return SNOW
    if t < T_COOL_MAX:
        return TAIGA if h >= H_TAIGA_MIN else PLAINS
    if t < T_TEMPERATE_MAX:
        return PLAINS
    if t < T_WARM_MAX:
        return SAVANNA if h < H_SAVANNA_MAX else PLAINS
    return DESERT


def patches(zones, wanted):
    """Connected areas (4-neighbour) of the wanted zones, at least MIN_PATCH_AREA big."""
    todo = {i for i, z in enumerate(zones) if z in wanted}
    min_cells = MIN_PATCH_AREA // (STEP * STEP)
    found = []
    while todo:
        start = todo.pop()
        stack, cells = [start], [start]
        while stack:
            i = stack.pop()
            col = i % N
            for j in (i - N, i + N, i - 1 if col else -1, i + 1 if col < N - 1 else -1):
                if j in todo:
                    todo.remove(j)
                    stack.append(j)
                    cells.append(j)
        if len(cells) >= min_cells:
            found.append(cells)
    return found


def side_info(found):
    """(distance from spawn to nearest big patch, that point, THAT patch's area)"""
    nearest_patch, nearest = min(
        ((p, i) for p in found for i in p),
        key=lambda pair: DISTS[pair[1]],
    )
    return DISTS[nearest], CENTRES[nearest], len(nearest_patch) * STEP * STEP


def angle_between(a, b):
    dot = a[0] * b[0] + a[1] * b[1]
    size = math.hypot(*a) * math.hypot(*b)
    return math.degrees(math.acos(max(-1.0, min(1.0, dot / size)))) if size else 0.0


def clamp01(v):
    return max(0.0, min(1.0, v))


def spawn_layout(d_cold, p_cold, d_hot, p_hot):
    """Returns (layout name or None, angle)."""
    if d_hot <= INSIDE_DIST and d_cold <= NEAR_DIST:
        return "in_hot_near_cold", 0.0
    if d_cold <= INSIDE_DIST and d_hot <= NEAR_DIST:
        return "in_cold_near_hot", 0.0
    angle = angle_between(p_cold, p_hot)
    if (INSIDE_DIST < d_cold <= BETWEEN_DIST and INSIDE_DIST < d_hot <= BETWEEN_DIST
            and angle >= BETWEEN_MIN_ANGLE):
        return "between", angle
    return None, angle


def check_seed(item):
    seed_text, seed = item
    if _LIB is None:
        load_engine()
    _LIB.sc_seed(_GEN, seed)

    # PHASE 0: coarse climate only. Any cold land and any hot land at all?
    _LIB.sc_grid(_GEN, MIN_XZ + COARSE_STEP // 2, MIN_XZ + COARSE_STEP // 2,
                 COARSE_STEP, COARSE_N, 0, _COARSE)
    raw = _COARSE[:]
    seen = {classify(raw[i], raw[i + 1]) for i in range(0, len(raw), 4) if raw[i + 2] >= C_LAND_MIN}
    has_cold = not seen.isdisjoint(COLD)
    has_hot = not seen.isdisjoint(HOT)
    if not (has_cold and has_hot):
        reason = "no cold/hot" if not (has_cold or has_hot) else ("no hot" if has_cold else "no cold")
        return ("MISS", seed_text, seed, reason)

    # PHASE 1: full map, patch sizes and spawn layout
    _LIB.sc_grid(_GEN, ORIGIN, ORIGIN, STEP, N, 1, _GRID)
    raw = _GRID[:]
    temps, hums, conts, biomes = raw[0::4], raw[1::4], raw[2::4], raw[3::4]
    zones = [WATER if b in OCEAN_BIOMES else classify(t, h) for t, h, b in zip(temps, hums, biomes)]

    mid = N // 2
    around_spawn = [zones[r * N + c] for r in range(mid - 4, mid + 4) for c in range(mid - 4, mid + 4)]
    if around_spawn.count(WATER) > len(around_spawn) // 2:
        return ("FAR", seed_text, seed, "ocean spawn")

    cold_patches = [p for p in patches(zones, COLD) if sum(1 for i in p if zones[i] == SNOW) >= MIN_CORE_CELLS]
    hot_patches = [p for p in patches(zones, HOT) if sum(1 for i in p if zones[i] == DESERT) >= MIN_CORE_CELLS]
    if not cold_patches or not hot_patches:
        return ("FAR", seed_text, seed, "patch too small")
    d_cold, p_cold, a_cold = side_info(cold_patches)
    d_hot, p_hot, a_hot = side_info(hot_patches)
    layout, angle = spawn_layout(d_cold, p_cold, d_hot, p_hot)
    if layout is None:
        return ("FAR", seed_text, seed, f"cold {int(d_cold)} hot {int(d_hot)}")

    # PHASE 2: villages
    bedrock = 1 if PLATFORM == "bedrock" else 0
    count = _LIB.sc_structures(_GEN, seed, 0, bedrock, MIN_XZ, MIN_XZ, MAX_XZ, MAX_XZ, _STRUCT, 200)
    groups = {"cold": 0, "middle": 0, "hot": 0}
    styles = set()
    for k in range(count):
        info = VILLAGE_BIOMES.get(_STRUCT[3 * k + 2])
        if info:
            styles.add(info[0])
            groups[info[1]] += 1
    total = sum(groups.values())
    if total < MIN_TOTAL_VILLAGES:
        return ("NEAR", seed_text, seed, f"villages {total}")

    # === SCORE ===
    closeness = clamp01((2600 - (d_cold + d_hot)) / 2000)
    layout_pts = 20 + 20 * closeness                                      # max 40
    if layout == "between":
        layout_pts *= 0.7 + 0.3 * clamp01((angle - BETWEEN_MIN_ANGLE) / 60)
    size_pts = 10 * min(1, a_cold / IDEAL_PATCH_AREA) + 10 * min(1, a_hot / IDEAL_PATCH_AREA)  # max 20
    village_pts = (5 * sum(1 for v in groups.values() if v)               # max 15
                   + 1.5 * len(styles)                                    # max 7.5
                   + 0.25 * min(total, 10))                               # max 2.5
    rare = [name for name, (bid, _) in RARE_BIOMES.items() if biomes.count(bid) >= RARE_MIN_CELLS]
    rare_pts = sum(RARE_BIOMES[name][1] for name in rare)                 # max 31
    score = round(layout_pts + size_pts + village_pts + rare_pts, 1)
    if score < MIN_SCORE:
        return ("NEAR", seed_text, seed, f"score {score}")

    mansion = _LIB.sc_structures(_GEN, seed, 1, bedrock, MIN_XZ, MIN_XZ, MAX_XZ, MAX_XZ, _STRUCT, 1) > 0
    result = {
        "seed_text": seed_text, "seed": seed, "score": score, "layout": layout,
        "dist_cold": int(d_cold), "dist_hot": int(d_hot), "cold_area": a_cold, "hot_area": a_hot,
        "villages": total, "villages_cold": groups["cold"], "villages_middle": groups["middle"],
        "villages_hot": groups["hot"], "village_types": ",".join(sorted(styles)),
        "rare_biomes": ",".join(rare), "has_mansion": mansion,
    }
    for z, name in enumerate(ZONE_NAMES):
        result[f"{name}_area"] = zones.count(z) * STEP * STEP
    return ("MATCH", result)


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
    paths = [path] if isinstance(path, str) else list(path)
    seen = set()
    words = []
    for p in paths:
        if not os.path.exists(p):
            raise FileNotFoundError(f"Wordlist '{p}' not found. Keep it in the same folder as a.py.")
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                w = line.strip()
                if w and w not in seen:
                    seen.add(w)
                    words.append(w)
    random.shuffle(words)
    return words


def safe_filename(text):
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", text)[:60] or "seed"


def make_progress_bar(ratio, width=10):
    ratio = max(0.0, min(1.0, ratio))
    filled = int(round(ratio * width))
    return f"[{'#' * filled}{'-' * (width - filled)}] {int(ratio * 100):3d}%"


def init_worker():
    """Ignore SIGINT in workers (so main handles Ctrl+C cleanly) and lower CPU priority."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x00004000)  # below normal
        except Exception:
            pass
    else:
        try:
            os.nice(10)
        except Exception:
            pass
    load_engine()


def chunkbase_url(seed):
    return (f"https://chunkbase.com/apps/seed-map#seed={seed}&platform={CHUNKBASE_PLATFORM}"
            "&dimension=overworld&view=biomes.hillshade&x=-151&z=-122&zoom=0.184")


def _readme_entry(name, temp_rel, shot_rel, heading="#"):
    return (
        f"{heading} {name}\n\n"
        f"| Temperature Map | Screenshot |\n"
        f"| :---: | :---: |\n"
        f'| <img src="{temp_rel}" alt="{name} temperature map" width="256"> | <img src="{shot_rel}" alt="{name}" width="214"> |\n'
    )


def update_readme(ranked_seeds, near_seeds=None, readme_path=README_PATH):
    sections = []
    for i, r in enumerate(ranked_seeds, 1):
        name = safe_filename(r["seed_text"])
        fname = f"{i:02d}_{name}.png"
        sections.append(_readme_entry(name, f"temperature_maps/{fname}", f"screenshots/{fname}", heading="#"))

    if near_seeds:
        near_blocks = []
        for i, r in enumerate(near_seeds, 1):
            name = safe_filename(r["seed_text"])
            fname = f"{i:02d}_{name}.png"
            near_blocks.append(
                _readme_entry(name, f"temperature_maps/near/{fname}", f"screenshots/near/{fname}", heading="##")
            )
        sections.append(
            f"<details>\n"
            f"<summary>Near seeds ({len(near_seeds)})</summary>\n\n"
            + "\n".join(near_blocks)
            + "\n</details>\n"
        )

    with open(readme_path, "w", encoding="utf-8") as f:
        f.write("\n".join(sections))
    print(f"✅ Updated {readme_path}")


def capture_chunkbase_screenshots(ranked_seeds, output_dir=SCREENSHOT_DIR, near_seeds=None, readme_path=README_PATH):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("\n[!] Playwright is not installed. Skipping screenshots.\n"
              "    Install it with: pip install playwright && playwright install chromium")
        return

    os.makedirs(output_dir, exist_ok=True)
    near_list = near_seeds or []
    jobs = [(i, r, output_dir, "") for i, r in enumerate(ranked_seeds, 1)]
    if near_list:
        near_dir = os.path.join(output_dir, "near")
        os.makedirs(near_dir, exist_ok=True)
        jobs += [(i, r, near_dir, "[NEAR] ") for i, r in enumerate(near_list, 1)]

    total_jobs = len(jobs)
    print(f"\n📸 Capturing {total_jobs} Chunkbase screenshots ({len(ranked_seeds)} matched, {len(near_list)} near) into '{output_dir}/'...")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not HEADED_BROWSER)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        try:
            for step, (i, result, target_dir, tag) in enumerate(jobs, 1):
                seed_text, seed = result["seed_text"], result["seed"]
                url = chunkbase_url(seed)
                out_path = os.path.join(target_dir, f"{i:02d}_{safe_filename(seed_text)}.png")
                try:
                    print(f"  [{step:02d}/{total_jobs}] {tag}{seed_text} ({seed}) -> {url}")
                    page.goto(url, wait_until="domcontentloaded", timeout=60000)
                    map_el = page.locator(CHUNKBASE_MAP_SELECTOR).first
                    map_el.wait_for(state="visible", timeout=30000)
                    map_el.scroll_into_view_if_needed()
                    if step == 1:
                        print(f"       First load: waiting {FIRST_LOAD_WAIT_MS // 1000}s so you can click icons/features...")
                        page.wait_for_timeout(FIRST_LOAD_WAIT_MS)
                    else:
                        page.wait_for_timeout(MAP_RENDER_WAIT_MS)
                    map_el.screenshot(path=out_path)
                    if CROP_LEFT or CROP_RIGHT or CROP_TOP or CROP_BOTTOM:
                        from PIL import Image
                        with Image.open(out_path) as img:
                            w, h = img.size
                            if w > CROP_LEFT + CROP_RIGHT and h > CROP_TOP + CROP_BOTTOM:
                                img.crop((CROP_LEFT, CROP_TOP, w - CROP_RIGHT, h - CROP_BOTTOM)).save(out_path)
                    print(f"       Saved -> {out_path}")
                except Exception as e:
                    print(f"       [!] Failed for seed '{seed_text}' ({seed}): {e}")
        except KeyboardInterrupt:
            print("\n[!] Ctrl+C received during screenshots. Closing browser...")
        finally:
            browser.close()

    print(f"✅ Screenshots saved in {os.path.abspath(output_dir)}")
    if readme_path:
        update_readme(ranked_seeds, near_list, readme_path)


def save_temperature_map(seed, path, scale=8):
    """PNG of the search rectangle. white=snow, teal=taiga, green=plains/forest,
    olive=savanna, orange=desert, light blue=ocean, dark blue=deep ocean,
    purple=mushroom island, black cross=spawn (0, 0). North is up."""
    colours = ((245, 245, 255), (60, 130, 120), (110, 180, 80), (190, 170, 60), (235, 130, 40), (95, 165, 225))
    deep_ocean_colour = (30, 65, 155)
    mushroom_colour = (150, 100, 170)
    _LIB.sc_seed(_GEN, seed)
    _LIB.sc_grid(_GEN, ORIGIN, ORIGIN, STEP, N, 1, _GRID)
    raw = _GRID[:]
    temps, hums, biomes = raw[0::4], raw[1::4], raw[3::4]
    cell_colours = []
    for t, h, b in zip(temps, hums, biomes):
        if b in DEEP_OCEAN_BIOMES:
            cell_colours.append(deep_ocean_colour)
        elif b in SHALLOW_OCEAN_BIOMES:
            cell_colours.append(colours[WATER])
        elif b == 14:
            cell_colours.append(mushroom_colour)
        else:
            cell_colours.append(colours[classify(t, h)])
    spawn = -MIN_XZ // STEP
    size = N * scale
    rows = bytearray()
    for py in range(size):
        rows.append(0)
        for px in range(size):
            col, row = px // scale, py // scale
            dx, dz = abs(px - spawn * scale), abs(py - spawn * scale)
            cross = (dx <= 1 and dz <= 10) or (dz <= 1 and dx <= 10)
            rows += bytes((0, 0, 0) if cross else cell_colours[row * N + col])

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


def save_sql(ranked):
    stem = (safe_filename(os.path.splitext(os.path.basename(WORDLIST_PATH))[0])
            if isinstance(WORDLIST_PATH, str) else "all_wordlists")
    path = os.path.join(HERE, f"seeds_{stem}.sql")
    suffix = 2
    while os.path.exists(path):
        path = os.path.join(HERE, f"seeds_{stem}_{suffix}.sql")
        suffix += 1

    columns = ["rank"] + list(ranked[0]) + ["chunkbase_url"]
    types = {str: "TEXT", bool: "BOOLEAN", float: "REAL", int: "BIGINT"}
    with open(path, "w", encoding="utf-8") as f:
        schema = ["    rank INT"] + [f"    {k} {types[type(v)]}" for k, v in ranked[0].items()]
        f.write("CREATE TABLE IF NOT EXISTS best_climate_seeds (\n" + ",\n".join(schema + ["    chunkbase_url TEXT"]) + "\n);\n\n")
        for i, r in enumerate(ranked, 1):
            values = [i] + list(r.values()) + [chunkbase_url(r["seed"])]
            sql = ", ".join("'" + v.replace("'", "''") + "'" if isinstance(v, str) else str(v) for v in values)
            f.write(f"INSERT INTO best_climate_seeds ({', '.join(columns)}) VALUES ({sql});\n")
    return path


def main():
    load_engine()  # fail early with a clear message if the library is missing
    all_words = load_wordlist()
    missed_words = load_missed_words()
    words = [w for w in all_words if w not in missed_words]

    total_cores = mp.cpu_count()
    cores = max(1, total_cores - (2 if total_cores > 4 else 1))
    print(f"Loaded {len(all_words):,} words (skipped {len(all_words) - len(words):,} previously rejected).")
    print(f"Igniting {cores}/{total_cores} CPU cores at below-normal priority (press Ctrl+C to stop & compile)...\n")

    found_seeds, near_seeds, seen_numeric_seeds, pending_missed = [], [], set(), []
    seen_near_seeds = set()
    stats = {"checked": 0, "miss": 0, "far": 0, "near": 0}
    interrupted = False
    start_time = time.perf_counter()
    last_draw = 0.0
    word_idx = 0

    missed_file = open(MISSED_WORDS_PATH, "a", encoding="utf-8")
    pool = mp.Pool(processes=cores, initializer=init_worker)
    try:
        while len(found_seeds) < TARGET_SEEDS and word_idx < len(words):
            batch = words[word_idx:word_idx + 2000]
            word_idx += len(batch)
            jobs = [(w, java_string_hashcode(w)) for w in batch]

            for outcome in pool.imap_unordered(check_seed, jobs, chunksize=25):
                status = outcome[0]
                stats["checked"] += 1
                now = time.perf_counter()
                rate = stats["checked"] / max(now - start_time, 1e-6)

                if status == "MATCH":
                    r = outcome[1]
                    if r["seed"] not in seen_numeric_seeds:
                        seen_numeric_seeds.add(r["seed"])
                        found_seeds.append(r)
                        sys.stdout.write(
                            f"\033[K[PASS] {make_progress_bar(1.0)} {r['seed_text']:<18} | score:{r['score']:<5} "
                            f"{r['layout']:<16} vil c/m/h:{r['villages_cold']}/{r['villages_middle']}/{r['villages_hot']} "
                            f"rare:{r['rare_biomes'] or '-'} ({len(found_seeds)}/{TARGET_SEEDS})\n")
                        sys.stdout.flush()
                    if len(found_seeds) >= TARGET_SEEDS:
                        break
                    continue

                _, seed_text, seed_num, reason = outcome
                stats[status.lower()] += 1
                pending_missed.append(seed_text)
                if status == "NEAR" and seed_num not in seen_near_seeds:
                    if reason.startswith("score ") and float(reason.split()[1]) >= MIN_NEAR_SCORE:
                        seen_near_seeds.add(seed_num)
                        near_seeds.append({"seed_text": seed_text, "seed": seed_num, "reason": reason})
                if status == "NEAR" or SHOW_EVERY_WORD_LINE or now - last_draw >= 0.05:
                    last_draw = now
                    bar = make_progress_bar({"MISS": 0.05, "FAR": 0.5, "NEAR": 0.85}[status])
                    end = "\n" if status == "NEAR" or SHOW_EVERY_WORD_LINE else "\r"
                    sys.stdout.write(
                        f"\033[K[{status:<4}] {bar} {seed_text:<18} | {reason:<18} "
                        f"({stats['checked']} chk | {rate:.0f}/s | {len(found_seeds)}/{TARGET_SEEDS} ok){end}")
                    sys.stdout.flush()

                if len(pending_missed) >= 100:
                    missed_file.write("\n".join(pending_missed) + "\n")
                    missed_file.flush()
                    pending_missed.clear()
    except KeyboardInterrupt:
        interrupted = True
        print(f"\n\n[!] Ctrl+C received! Compiling {len(found_seeds)} seeds found so far...")
    finally:
        if pending_missed:
            missed_file.write("\n".join(pending_missed) + "\n")
        missed_file.close()
        pool.terminate()
        pool.join()

    elapsed = max(time.perf_counter() - start_time, 1e-6)
    print(f"\nSummary: checked {stats['checked']:,} words in {elapsed:.1f}s ({stats['checked'] / elapsed:.1f}/s) | "
          f"{stats['miss']:,} miss | {stats['far']:,} far | {stats['near']:,} near | {len(found_seeds)} matched.")

    if not found_seeds:
        print("\nNo matching seeds were found. Nothing to save.")
        return

    ranked = sorted(found_seeds, key=lambda r: (-r["score"], r["dist_cold"] + r["dist_hot"]))
    status = "INTERRUPTED - PARTIAL RESULTS" if interrupted else f"TOP {len(ranked)} SEEDS"
    print("\n" + "=" * 80 + f"\n🏆 {status} 🏆\n" + "=" * 80)
    for i, r in enumerate(ranked, 1):
        print(f"#{i:02d} {r['seed_text']:<20} | {r['score']:<5} | {r['layout']:<16} | {chunkbase_url(r['seed'])}")
    print("=" * 80)
    print(f"✅ Data saved to {save_sql(ranked)}")

    os.makedirs(TEMP_MAP_DIR, exist_ok=True)
    for i, r in enumerate(ranked, 1):
        save_temperature_map(r["seed"], os.path.join(TEMP_MAP_DIR, f"{i:02d}_{safe_filename(r['seed_text'])}.png"))
    if near_seeds:
        near_temp_dir = os.path.join(TEMP_MAP_DIR, "near")
        os.makedirs(near_temp_dir, exist_ok=True)
        for i, r in enumerate(near_seeds, 1):
            save_temperature_map(r["seed"], os.path.join(near_temp_dir, f"{i:02d}_{safe_filename(r['seed_text'])}.png"))
    print(f"✅ Temperature maps saved in {TEMP_MAP_DIR}")

    capture_chunkbase_screenshots(ranked, near_seeds=near_seeds)


if __name__ == "__main__":
    mp.freeze_support()
    main()
