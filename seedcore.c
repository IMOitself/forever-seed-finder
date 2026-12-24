/* seedcore: thin ctypes layer over xpple/cubiomes (MIT), Minecraft 26.4 / Bedrock 26.70 */
#include <stdlib.h>
#include <stdint.h>
#include "generator.h"
#include "finders.h"
#ifdef _WIN32
#define API __declspec(dllexport)
#else
#define API
#endif

API void *sc_new(void) {
    Generator *g = (Generator *)calloc(1, sizeof(Generator));
    if (g) setupGenerator(g, MC_26_4, 0);
    return g;
}

API void sc_seed(void *h, int64_t seed) { applySeed((Generator *)h, DIM_OVERWORLD, (uint64_t)seed); }

/* n*n samples, row = z. out has 4 ints per cell: temperature, humidity, continentalness (x10000), biome id */
API void sc_grid(void *h, int x0, int z0, int step, int n, int want_biome, int32_t *out) {
    Generator *g = (Generator *)h;
    uint32_t flags = want_biome ? 0 : (SAMPLE_NO_BIOME | SAMPLE_NO_DEPTH);
    uint64_t dat = 0;
    for (int j = 0; j < n; j++) for (int i = 0; i < n; i++) {
        int64_t np[6];
        int x = x0 + i * step, z = z0 + j * step;
        /* y = 320 (80 in quarts) keeps cave biomes out of the surface map */
        int id = sampleBiomeNoise(&g->bn, np, x >> 2, 80, z >> 2, &dat, flags);
        int32_t *o = out + 4 * (j * n + i);
        o[0] = (int32_t)np[0]; o[1] = (int32_t)np[1]; o[2] = (int32_t)np[2];
        o[3] = want_biome ? id : -1;
    }
}

/* MT19937, only the first few outputs are needed */
static void mt_first(uint32_t seed, uint32_t *r, int count) {
    uint32_t s[397 + 8];
    s[0] = seed;
    for (int k = 1; k < 397 + count; k++) s[k] = 1812433253u * (s[k-1] ^ (s[k-1] >> 30)) + k;
    for (int k = 0; k < count; k++) {
        uint32_t y = (s[k] & 0x80000000u) | (s[k+1] & 0x7fffffffu);
        y = s[k+397] ^ (y >> 1) ^ ((y & 1) ? 0x9908b0dfu : 0);
        y ^= y >> 11;
        y ^= (y << 7) & 0x9d2c5680u;
        y ^= (y << 15) & 0xefc60000u;
        r[k] = y ^ (y >> 18);
    }
}

static int fdiv(int a, int b) { int q = a / b; return (a % b != 0 && a < 0) ? q - 1 : q; }

/* kind: 0 village, 1 mansion. out: x, z, biome per hit */
API int sc_structures(void *h, int64_t seed, int kind, int bedrock, int x0, int z0, int x1, int z1, int32_t *out, int max) {
    Generator *g = (Generator *)h;
    int type = kind ? Mansion : Village;
    int spacing = kind ? 80 : 34, range = kind ? 60 : 26;
    uint64_t salt = kind ? 10387319ULL : 10387312ULL;
    int reg = spacing * 16, count = 0;
    for (int rz = fdiv(z0, reg); rz <= fdiv(z1, reg); rz++)
    for (int rx = fdiv(x0, reg); rx <= fdiv(x1, reg); rx++) {
        Pos p;
        if (bedrock) {
            uint32_t r[4];
            uint64_t rs = (uint64_t)(int64_t)rx * 341873128712ULL + (uint64_t)(int64_t)rz * 132897987541ULL + (uint64_t)seed + salt;
            mt_first((uint32_t)rs, r, 4);
            int cx = (int)(r[0] % range + r[1] % range) / 2;
            int cz = (int)(r[2] % range + r[3] % range) / 2;
            p.x = (rx * spacing + cx) * 16 + 8;
            p.z = (rz * spacing + cz) * 16 + 8;
        } else if (!getStructurePos(type, MC_26_4, (uint64_t)seed, rx, rz, &p)) continue;
        if (p.x < x0 || p.x > x1 || p.z < z0 || p.z > z1) continue;
        if (!isViableStructurePos(type, g, p.x, p.z, 0)) continue;
        int id = getBiomeAt(g, 4, p.x >> 2, 80, p.z >> 2);
        if (bedrock && !kind && !(id == plains || id == sunflower_plains || id == desert || id == savanna
              || id == taiga || id == snowy_tundra || id == snowy_taiga || id == meadow)) continue;
        if (count >= max) return count;
        out[3*count] = p.x; out[3*count+1] = p.z; out[3*count+2] = id; count++;
    }
    return count;
}
