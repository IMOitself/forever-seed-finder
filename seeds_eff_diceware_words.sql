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

INSERT INTO best_seeds VALUES (1, 'headstand', -200302090, 1144, 4, 1, 1, False, False, 3850240, 1998848, 98304, 2392064, 3489792, 688128, 0, 65536, 0, 0, 'https://chunkbase.com/apps/seed-map#seed=-200302090&platform=bedrock_26_70&dimension=overworld&view=biomes.hillshade&x=-135&z=-56&zoom=0.45');
INSERT INTO best_seeds VALUES (2, 'catapult', 47090712, 1144, 2, 1, 2, False, False, 1425408, 6569984, 49152, 540672, 1835008, 2080768, 65536, 32768, 0, 0, 'https://chunkbase.com/apps/seed-map#seed=47090712&platform=bedrock_26_70&dimension=overworld&view=biomes.hillshade&x=-135&z=-56&zoom=0.45');
