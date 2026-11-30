/* Content-defined chunking helper for the generation store (research only).
 *
 * usage: chunker <file> <chunk-directory>
 * prints one line per chunk: "<id> <length>" where id is a 64-bit FNV-1a digest of the chunk
 * rendered as 16 hex digits.  Chunk files are written to <chunk-directory>/<first two hex>/<id>
 * unless they already exist.
 *
 * Boundaries come from a gear rolling hash: cut when the low 16 bits are zero, with a 16 KiB
 * minimum and a 256 KiB maximum, giving a ~64 KiB average.  Whole-file integrity is checked with
 * SHA-256 by the Python caller; the chunk id is an addressing hint, not a cryptographic claim.
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <sys/stat.h>
#include <errno.h>

#define MIN_CHUNK (16u * 1024u)
#define MAX_CHUNK (256u * 1024u)
#define MASK ((1u << 16) - 1)

static uint64_t gear[256];

static void init_gear(void) {
    uint64_t state = 0x9e3779b97f4a7c15ULL;
    for (int i = 0; i < 256; i++) {
        state ^= state >> 12;
        state ^= state << 25;
        state ^= state >> 27;
        gear[i] = state * 2685821657736338717ULL;
    }
}

static uint64_t fnv(const unsigned char *data, size_t length) {
    uint64_t h = 1469598103934665603ULL;
    for (size_t i = 0; i < length; i++) {
        h ^= data[i];
        h *= 1099511628211ULL;
    }
    return h;
}

int main(int argc, char **argv) {
    if (argc != 3) {
        fprintf(stderr, "usage: %s <file> <chunk-directory>\n", argv[0]);
        return 2;
    }
    init_gear();
    FILE *in = fopen(argv[1], "rb");
    if (!in) { perror("open input"); return 1; }

    unsigned char *buffer = malloc(MAX_CHUNK);
    if (!buffer) return 1;

    size_t used = 0;
    uint64_t hash = 0;
    int c;
    while ((c = fgetc(in)) != EOF) {
        buffer[used++] = (unsigned char)c;
        hash = (hash << 1) + gear[(unsigned char)c];
        int boundary = used >= MIN_CHUNK && ((hash & MASK) == 0 || used >= MAX_CHUNK);
        if (!boundary) continue;

        uint64_t id = fnv(buffer, used);
        char directory[4096];
        snprintf(directory, sizeof directory, "%s/%02x", argv[2], (unsigned)(id & 0xff));
        mkdir(directory, 0777);
        char path[8192];
        snprintf(path, sizeof path, "%s/%016llx", directory, (unsigned long long)id);
        struct stat info;
        if (stat(path, &info) != 0) {
            FILE *out = fopen(path, "wb");
            if (!out) { perror("write chunk"); return 1; }
            if (fwrite(buffer, 1, used, out) != used) { perror("short write"); return 1; }
            fclose(out);
        }
        printf("%016llx %zu\n", (unsigned long long)id, used);
        used = 0;
        hash = 0;
    }
    if (used > 0) {
        uint64_t id = fnv(buffer, used);
        char directory[4096];
        snprintf(directory, sizeof directory, "%s/%02x", argv[2], (unsigned)(id & 0xff));
        mkdir(directory, 0777);
        char path[8192];
        snprintf(path, sizeof path, "%s/%016llx", directory, (unsigned long long)id);
        struct stat info;
        if (stat(path, &info) != 0) {
            FILE *out = fopen(path, "wb");
            if (!out) { perror("write chunk"); return 1; }
            if (fwrite(buffer, 1, used, out) != used) { perror("short write"); return 1; }
            fclose(out);
        }
        printf("%016llx %zu\n", (unsigned long long)id, used);
    }
    fclose(in);
    free(buffer);
    return 0;
}
