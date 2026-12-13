/* TJ-EXP-002 research workload.
 *
 * Allocation-free on purpose: the malloc path on this glibc probes `getrandom`,
 * which classifies a workload `Nondeterministic` and disables reuse. This
 * program calls open/read/write/close only, never calls getenv, and computes
 * its output from the input bytes alone.
 *
 * The output size and the amount of dependent computation between the read and
 * the write are compile-time so that one source gives both shapes the session
 * needs: a compute-heavy, small-output command (experiment 1) and a
 * restore-heavy, large-output command (experiment 2).
 *
 * usage: workload <input> <output>
 */

#include <fcntl.h>
#include <unistd.h>

#define BLOCK 65536

#ifndef TJEXP2_BLOCKS
#define TJEXP2_BLOCKS 1 /* output size = TJEXP2_BLOCKS * 65536 bytes */
#endif
#ifndef TJEXP2_ROUNDS
#define TJEXP2_ROUNDS 1 /* dependent passes over the input bytes */
#endif

static unsigned char inbuf[BLOCK];
static unsigned char block[BLOCK];
static char line[64];

static int write_all(int fd, const unsigned char *buf, unsigned long len) {
    unsigned long done = 0;
    while (done < len) {
        ssize_t n = write(fd, buf + done, len - done);
        if (n <= 0) return -1;
        done += (unsigned long)n;
    }
    return 0;
}

static int fail(const char *message, unsigned long len) {
    (void)write_all(2, (const unsigned char *)message, len);
    return 1;
}

int main(int argc, char **argv) {
    if (argc != 3) return fail("usage: workload <input> <output>\n", 30);

    int in = open(argv[1], O_RDONLY);
    if (in < 0) return fail("workload: cannot open input\n", 28);

    unsigned long total = 0;
    for (;;) {
        ssize_t n = read(in, inbuf + total, BLOCK - total);
        if (n < 0) return fail("workload: cannot read input\n", 28);
        if (n == 0) break;
        total += (unsigned long)n;
        if (total == BLOCK) break; /* inputs are smaller than one block here */
    }
    close(in);

    unsigned long long hash = 1469598103934665603ULL;
    for (int round = 0; round < TJEXP2_ROUNDS; round++) {
        for (unsigned long i = 0; i < total; i++) {
            hash ^= (unsigned long long)inbuf[i] + (unsigned long long)round;
            hash *= 1099511628211ULL;
        }
    }

    int out = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (out < 0) return fail("workload: cannot open output\n", 29);

    for (int b = 0; b < TJEXP2_BLOCKS; b++) {
        for (int i = 0; i < BLOCK; i++) {
            unsigned long long v = hash + (unsigned long long)b;
            block[i] = (unsigned char)(((v >> ((i & 7) * 8)) & 0xffU) ^ (unsigned char)(i * 13 + b));
        }
        if (write_all(out, block, BLOCK) != 0) return fail("workload: cannot write\n", 23);
    }
    close(out);

    /* Hand-rolled decimal so no stdio and no allocator is reached. */
    int pos = 0;
    line[pos++] = 'b';
    line[pos++] = 'y';
    line[pos++] = 't';
    line[pos++] = 'e';
    line[pos++] = 's';
    line[pos++] = ' ';
    char digits[24];
    int d = 0;
    unsigned long remaining = total;
    do {
        digits[d++] = (char)('0' + (int)(remaining % 10));
        remaining /= 10;
    } while (remaining > 0 && d < 24);
    while (d > 0) line[pos++] = digits[--d];
    line[pos++] = '\n';
    return write_all(1, (const unsigned char *)line, (unsigned long)pos) == 0 ? 0 : 1;
}
