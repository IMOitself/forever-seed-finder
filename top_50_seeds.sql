CREATE TABLE IF NOT EXISTS best_seeds (
    rank INT,
    seed_text TEXT,
    seed BIGINT,
    desert_to_snow_dist INT,
    villages INT,
    unique_villages INT,
    bonus_points INT,
    spawn_in_between BOOLEAN,
    has_mansion BOOLEAN,
    desert_area INT,
    snow_area INT,
    swamp_area INT,
    savanna_area INT,
    plains_area INT,
    taiga_area INT,
    mushroom_area INT,
    old_growth_area INT,
    stony_peaks_area INT,
    pale_garden_area INT,
    chunkbase_url TEXT
);

INSERT INTO best_seeds VALUES (1, 'demonstrations', 152474372, 1086, 2, 1, 1, False, False, 2490368, 2457600, 638976, 458752, 3440640, 1179648, 0, 311296, 0, 0, 'https://chunkbase.com/apps/seed-map#seed=152474372');
INSERT INTO best_seeds VALUES (2, 'newreview', 278063352, 1144, 3, 1, 6, True, False, 2342912, 1916928, 229376, 2048000, 4866048, 1736704, 0, 147456, 0, 0, 'https://chunkbase.com/apps/seed-map#seed=278063352');
INSERT INTO best_seeds VALUES (3, 'owyhee', -1003524649, 1144, 2, 1, 5, True, False, 3194880, 3014656, 0, 1736704, 2048000, 245760, 0, 0, 0, 0, 'https://chunkbase.com/apps/seed-map#seed=-1003524649');
