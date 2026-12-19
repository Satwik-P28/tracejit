#include <stdint.h>
#include <stdio.h>
#include <string.h>

int main(int argc, char **argv) {
    if (argc != 2) {
        fprintf(stderr, "usage: consumer PARAM\n");
        return 2;
    }
    const char *param = argv[1];
    uint64_t h = 1469598103934665603ULL;
    unsigned char buf[65536];
    size_t total = 0;
    size_t n;
    while ((n = fread(buf, 1, sizeof buf, stdin)) > 0) {
        total += n;
        size_t i = 0;
        for (; i + 8 <= n; i += 8) {
            uint64_t w;
            memcpy(&w, buf + i, sizeof w);
            h ^= w;
            h *= 1099511628211ULL;
            h ^= h >> 32;
        }
        for (; i < n; i++) {
            h ^= buf[i];
            h *= 1099511628211ULL;
            h ^= h >> 32;
        }
    }
    if (ferror(stdin)) {
        perror("consumer");
        return 1;
    }
    printf("%s %016llx %zu\n", param, (unsigned long long)h, total);
    return 0;
}
