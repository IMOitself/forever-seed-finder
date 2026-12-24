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
    args = parser.parse_args()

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
