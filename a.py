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
# Separate from the older scripts' files. DELETE IT after changing any scoring setting.
MISSED_WORDS_PATH = os.path.join(HERE, "missed_words_snow_desert.txt")
LIB_PATH = os.path.join(HERE, "seedcore.dll" if os.name == "nt" else "seedcore.so")
PLATFORM = "bedrock"                 # "bedrock" or "java" (only changes village/mansion positions)

# Search rectangle: four level-4 maps around spawn
MIN_XZ, MAX_XZ = -2112, 1983
STEP = 64                            # 64 x 64 samples
COARSE_STEP = 256                    # quick reject pass

# Snow and desert (blocks)
MIN_PATCH_AREA = 900 * 900           # minimum size of the snow area AND the desert area (bigger scores nothing extra)
MIN_DESERT_CELLS = 50                # the hot area needs this many samples of the real desert biome (not badlands)
INSIDE_DIST = 96                     # spawn counts as "inside" a zone within this distance
NEAR_DIST = 800                      # inside one zone: the other must be this close
BETWEEN_DIST = 1400                  # between: both zones must be this close
BETWEEN_MIN_ANGLE = 100              # between: degrees separating the two directions from spawn

# Score = 0..100 for how close snow and desert are, plus the two bonuses
BONUS_DIST = 1500                    # a mansion / mushroom island counts if this close to spawn
MANSION_BONUS = 10
MUSHROOM_BONUS = 10
MUSHROOM_MIN_CELLS = 4

MIN_TOTAL_VILLAGES = 3               # anywhere in the rectangle, not near spawn. 0 turns this off
MIN_SCORE = 45
MIN_NEAR_SCORE = 35                  # only keep NEAR seeds with score >= this value for maps/screenshots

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

MUSHROOM_BIOME, DESERT_BIOME = 14, 2
MANSION_BIOMES = {29, 186}           # dark forest, pale garden
MANSION_CHECK = 32                   # Bedrock: every biome this far around the mansion must be one of those

VILLAGE_BIOME_IDS = {1, 129, 177, 2, 35, 5, 12, 30}

_LIB = _GEN = _GRID = _COARSE = _STRUCT = _AREA = None


def load_engine():
    """Load the C library once per process."""
    global _LIB, _GEN, _GRID, _COARSE, _STRUCT, _AREA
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
    _AREA = (ctypes.c_int32 * (4 * (MANSION_CHECK // 2 + 1) ** 2))()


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


def nearest_point(cells):
    """(distance from spawn, point) of the closest cell."""
    i = min(cells, key=DISTS.__getitem__)
    return DISTS[i], CENTRES[i]


def mansions(seed, bedrock):
    """Mansion positions. The C library only checks the centre biome, so re-check the area here."""
    count = _LIB.sc_structures(_GEN, seed, 1, bedrock, MIN_XZ, MIN_XZ, MAX_XZ, MAX_XZ, _STRUCT, 50)
    found = [(_STRUCT[3 * k], _STRUCT[3 * k + 1]) for k in range(count)]
    if not bedrock:
        return found
    side = MANSION_CHECK // 2 + 1        # one sample every 4 blocks
    real = []
    for x, z in found:
        _LIB.sc_grid(_GEN, x - MANSION_CHECK, z - MANSION_CHECK, 4, side, 1, _AREA)
        if all(b in MANSION_BIOMES for b in _AREA[:][3::4]):
            real.append((x, z))
    return real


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
    has_snow, has_desert = SNOW in seen, DESERT in seen
    if not (has_snow and has_desert):
        reason = "no snow/desert" if not (has_snow or has_desert) else ("no desert" if has_snow else "no snow")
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

    snow = [i for p in patches(zones, (SNOW,)) for i in p]
    desert = [i for p in patches(zones, (DESERT,))
              if sum(1 for i in p if biomes[i] == DESERT_BIOME) >= MIN_DESERT_CELLS
              for i in p if biomes[i] == DESERT_BIOME]
    if not snow or not desert:
        return ("FAR", seed_text, seed, "no big snow" if not snow else "no big desert")
    d_snow, p_snow = nearest_point(snow)
    d_desert, p_desert = nearest_point(desert)
    layout, angle = spawn_layout(d_snow, p_snow, d_desert, p_desert)
    if layout is None:
        return ("FAR", seed_text, seed, f"snow {int(d_snow)} des {int(d_desert)}")

    # PHASE 2: villages
    bedrock = 1 if PLATFORM == "bedrock" else 0
    count = _LIB.sc_structures(_GEN, seed, 0, bedrock, MIN_XZ, MIN_XZ, MAX_XZ, MAX_XZ, _STRUCT, 200)
    total = sum(1 for k in range(count) if _STRUCT[3 * k + 2] in VILLAGE_BIOME_IDS)
    if total < MIN_TOTAL_VILLAGES:
        return ("NEAR", seed_text, seed, f"villages {total}")

    # === SCORE ===
    close_pts = 100 * clamp01(1 - (d_snow + d_desert) / (2 * BETWEEN_DIST))
    mansion_dist = min((int(math.hypot(x, z)) for x, z in mansions(seed, bedrock)), default=-1)
    mush = [DISTS[i] for i, b in enumerate(biomes) if b == MUSHROOM_BIOME]
    mushroom_dist = int(min(mush)) if len(mush) >= MUSHROOM_MIN_CELLS else -1
    score = close_pts
    if 0 <= mansion_dist <= BONUS_DIST:
        score += MANSION_BONUS
    if 0 <= mushroom_dist <= BONUS_DIST:
        score += MUSHROOM_BONUS
    score = round(score, 1)
    if score < MIN_SCORE:
        return ("NEAR", seed_text, seed, f"score {score}")

    result = {
        "seed_text": seed_text, "seed": seed, "score": score, "layout": layout,
        "dist_snow": int(d_snow), "dist_desert": int(d_desert),
        "mansion_dist": mansion_dist, "mushroom_dist": mushroom_dist, "villages": total,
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
        f.write("CREATE TABLE IF NOT EXISTS best_snow_desert_seeds (\n" + ",\n".join(schema + ["    chunkbase_url TEXT"]) + "\n);\n\n")
        for i, r in enumerate(ranked, 1):
            values = [i] + list(r.values()) + [chunkbase_url(r["seed"])]
            sql = ", ".join("'" + v.replace("'", "''") + "'" if isinstance(v, str) else str(v) for v in values)
            f.write(f"INSERT INTO best_snow_desert_seeds ({', '.join(columns)}) VALUES ({sql});\n")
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
                            f"{r['layout']:<16} snow:{r['dist_snow']} desert:{r['dist_desert']} "
                            f"mansion:{r['mansion_dist']} mushroom:{r['mushroom_dist']} ({len(found_seeds)}/{TARGET_SEEDS})\n")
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

    ranked = sorted(found_seeds, key=lambda r: (-r["score"], r["dist_snow"] + r["dist_desert"]))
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
