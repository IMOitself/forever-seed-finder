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

INSERT INTO best_seeds VALUES (1, 'Novoyavorivs''k', -1774627277, 1144, 3, 1, 1, False, False, 2129920, 1359872, 49152, 507904, 5242880, 2260992, 0, 393216, 0, 0, 'https://chunkbase.com/apps/seed-map#seed=-1774627277');
INSERT INTO best_seeds VALUES (2, 'Raja Pur Khurd', 1960049661, 1144, 2, 1, 6, True, False, 3014656, 2686976, 311296, 2064384, 3145728, 557056, 0, 81920, 0, 0, 'https://chunkbase.com/apps/seed-map#seed=1960049661');
INSERT INTO best_seeds VALUES (3, 'Qiqihar', 1987003977, 1144, 2, 1, 1, False, False, 1998848, 475136, 16384, 1638400, 3293184, 868352, 0, 262144, 0, 0, 'https://chunkbase.com/apps/seed-map#seed=1987003977');
