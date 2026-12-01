#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>
int main(int argc, char **argv) {
    int fd = open(argv[1], O_RDONLY | O_DIRECTORY);
    if (fd < 0) return 3;
    char buffer[32768];
    if (argc > 2) memset(buffer, argv[2][0], sizeof buffer);
    unsigned long long h = 1469598103934665603ULL;
    long total = 0, calls = 0;
    for (;;) {
        long got = syscall(SYS_getdents64, fd, buffer, sizeof buffer);
        if (got <= 0) break;
        calls++;
        total += got;
        for (long i = 0; i < got; i++) { h ^= (unsigned char)buffer[i]; h *= 1099511628211ULL; }
    }
    printf("%llx total=%ld calls=%ld\n", h, total, calls);
    return 0;
}
