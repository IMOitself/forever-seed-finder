import argparse
import glob
import os
import re
import sys

import a


INSERT_RE = re.compile(
    r"INSERT INTO (?:best_seeds|best_climate_seeds)(?: \([^)]*\))? VALUES \((\d+), '((?:[^']|'')*)', (-?\d+),"
)


def load_all_sql_seeds():
    """Collect seeds from every .sql file in the current directory."""
    seeds = []
    seen = set()
    for path in sorted(glob.glob("*.sql")):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                m = INSERT_RE.match(line.strip())
                if m:
                    seed_text = m.group(2).replace("''", "'")
                    seed = int(m.group(3))
                    if seed not in seen:
                        seen.add(seed)
                        seeds.append({"seed_text": seed_text, "seed": seed})
    return seeds


def main():
    parser = argparse.ArgumentParser(description="Generate temperature maps and/or Chunkbase screenshots for *.sql seeds.")
    parser.add_argument("--temp-only", action="store_true", help="Only generate temperature_maps PNGs (skip screenshots).")
    parser.add_argument("--crop-only", action="store_true", help="Only crop existing PNGs in screenshots/ and exit.")
    args = parser.parse_args()

    if args.crop_only:
        from PIL import Image
        paths = sorted(glob.glob(os.path.join(a.SCREENSHOT_DIR, "*.png")))
        for path in paths:
            with Image.open(path) as img:
                w, h = img.size
                if w > a.CROP_LEFT + a.CROP_RIGHT and h > a.CROP_TOP + a.CROP_BOTTOM:
                    img.crop((a.CROP_LEFT, a.CROP_TOP, w - a.CROP_RIGHT, h - a.CROP_BOTTOM)).save(path)
                    print(f"Cropped -> {path}")
                else:
                    print(f"Skipped (too small: {w}x{h}) -> {path}")
        print(f"✅ Done cropping {len(paths)} PNGs in {a.SCREENSHOT_DIR}")
        return

    seeds = load_all_sql_seeds()
    if not seeds:
        print("No seeds found in any *.sql files.")
        sys.exit(0)

    print(f"Found {len(seeds)} unique seeds across *.sql files:")
    for i, entry in enumerate(seeds, 1):
        print(f"  {i:02d}. {entry['seed_text']} ({entry['seed']})")

    # Generate temperature maps without re-scoring
    a.load_engine()
    os.makedirs(a.TEMP_MAP_DIR, exist_ok=True)
    for i, entry in enumerate(seeds, 1):
        out_path = os.path.join(a.TEMP_MAP_DIR, f"{i:02d}_{a.safe_filename(entry['seed_text'])}.png")
        a.save_temperature_map(entry["seed"], out_path)
    print(f"✅ Temperature maps saved in {a.TEMP_MAP_DIR}")

    if not args.temp_only:
        # Uses a.py's single persistent headed browser (60s wait on first load, 3s after)
        a.capture_chunkbase_screenshots(seeds)


if __name__ == "__main__":
    main()
