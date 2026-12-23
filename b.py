import glob
import re
import sys

import a


INSERT_RE = re.compile(
    r"INSERT INTO best_seeds VALUES \((\d+), '((?:[^']|'')*)', (-?\d+),"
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
                        seeds.append((seed_text, seed))
    return seeds


def main():
    seeds = load_all_sql_seeds()
    if not seeds:
        print("No seeds found in any *.sql files.")
        sys.exit(0)

    print(f"Found {len(seeds)} unique seeds across *.sql files:")
    for i, (seed_text, seed) in enumerate(seeds, 1):
        print(f"  {i:02d}. {seed_text} ({seed})")

    # Uses a.py's single persistent headed browser (60s wait on first load, 3s after)
    a.capture_chunkbase_screenshots(seeds)


if __name__ == "__main__":
    main()
