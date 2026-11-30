// Descriptor-semantics fixture for the Phase 9 audit.
//
// Every mode prints one deterministic line about descriptor state, so a replayed run can be
// compared byte-for-byte with a native run from the same starting state. The point is to ask, for
// each semantic class, whether the engine *admits* it and, if it does, whether the admitted replay
// is observably identical to native execution.
//
//   nonblock-own       F_GETFL / F_SETFL(O_NONBLOCK) on a description this process opened
//   dup-shared-flags   the same rewrite through a dup2 alias: an open file description is shared
//   dup-shared-offset  two descriptors on one description, read through each, offsets are shared
//   fd-recycle         close a descriptor and let the next open reuse the number
//   close-range        close every descriptor above stderr
//
// Usage: descriptor_audit <mode> <directory>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

// glibc initialises its malloc tcache key with `getrandom` on the first malloc, so a fixture that
// uses stdio would read randomness before touching a descriptor at all: the engine then refuses it
// as nondeterministic and the descriptor class is never exercised. Formatting into a stack buffer
// and calling `write` keeps the fixture from allocating.
static void emit(const char *format, ...) {
    char buffer[256];
    va_list arguments;
    va_start(arguments, format);
    int length = vsnprintf(buffer, sizeof buffer, format, arguments);
    va_end(arguments);
    if (length > 0) {
        ssize_t ignored = write(1, buffer, (size_t)length);
        (void)ignored;
    }
}

static int write_file(const char *path, const char *text) {
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) return -1;
    size_t length = strlen(text);
    ssize_t written = write(fd, text, length);
    close(fd);
    return written == (ssize_t)length ? 0 : -1;
}

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "usage: %s <mode> <directory>\n", argv[0]);
        return 2;
    }
    const char *mode = argv[1];
    const char *dir = argv[2];
    char first[512];
    char second[512];
    snprintf(first, sizeof first, "%s/one.txt", dir);
    snprintf(second, sizeof second, "%s/two.txt", dir);
    // The harness may pre-create the inputs, so the fixture can be a pure reader: a fixture that
    // writes its own inputs has an effect, and the engine refuses those for reasons unrelated to
    // descriptor semantics.
    if (getenv("DESC_AUDIT_PREPARED") == NULL) {
        if (write_file(first, "ABCDEFGH") != 0 || write_file(second, "mnopqrst") != 0) {
            perror("setup");
            return 1;
        }
    }

    if (strcmp(mode, "nonblock-own") == 0) {
        int fd = open(first, O_RDONLY);
        if (fd < 0) { perror("open"); return 1; }
        int before = fcntl(fd, F_GETFL);
        int changed = fcntl(fd, F_SETFL, before | O_NONBLOCK);
        int after = fcntl(fd, F_GETFL);
        emit("before_nonblock=%d set_ok=%d after_nonblock=%d\n",
               (before & O_NONBLOCK) != 0, changed == 0, (after & O_NONBLOCK) != 0);
        close(fd);
        return 0;
    }

    if (strcmp(mode, "dup-shared-flags") == 0) {
        int fd = open(first, O_RDONLY);
        if (fd < 0) { perror("open"); return 1; }
        int alias = fcntl(fd, F_DUPFD_CLOEXEC, 9);
        if (alias < 0) { perror("dup"); return 1; }
        int flags = fcntl(alias, F_GETFL);
        // The rewrite happens through the alias. If the engine models descriptor state per
        // descriptor number rather than per open file description, this is where it shows.
        int changed = fcntl(alias, F_SETFL, flags | O_NONBLOCK);
        int seen_via_original = fcntl(fd, F_GETFL);
        emit("alias=%d set_ok=%d shared_nonblock=%d\n", alias,
               changed == 0, (seen_via_original & O_NONBLOCK) != 0);
        close(alias);
        close(fd);
        return 0;
    }

    if (strcmp(mode, "dup-shared-offset") == 0) {
        int fd = open(first, O_RDONLY);
        if (fd < 0) { perror("open"); return 1; }
        int alias = dup(fd);
        if (alias < 0) { perror("dup"); return 1; }
        char one[3] = {0};
        char two[3] = {0};
        ssize_t a = read(fd, one, 2);
        ssize_t b = read(alias, two, 2);
        emit("read1=%zd:%.*s read2=%zd:%.*s\n", a, (int)a, one, b, (int)b, two);
        close(alias);
        close(fd);
        return 0;
    }

    if (strcmp(mode, "fd-recycle") == 0) {
        int fd = open(first, O_RDONLY);
        if (fd < 0) { perror("open"); return 1; }
        char buffer[9] = {0};
        ssize_t first_read = read(fd, buffer, 8);
        close(fd);
        int recycled = open(second, O_RDONLY);
        if (recycled < 0) { perror("open"); return 1; }
        char other[9] = {0};
        ssize_t second_read = read(recycled, other, 8);
        emit("first=%zd:%.*s reused_number=%d second=%zd:%.*s\n", first_read,
               (int)first_read, buffer, recycled == fd, second_read, (int)second_read, other);
        close(recycled);
        return 0;
    }

    if (strcmp(mode, "close-range") == 0) {
        int fd = open(first, O_RDONLY);
        if (fd < 0) { perror("open"); return 1; }
        // Reserve the lowest descriptor, which is 3 in a sanitised child.
        long closed = syscall(SYS_close_range, 3u, ~0u, 0u);
        int after = open(second, O_RDONLY);
        char buffer[9] = {0};
        ssize_t read_after = after < 0 ? -1 : read(after, buffer, 8);
        emit("closed=%ld reopened=%d read=%zd:%.*s\n", closed, after, read_after,
               (int)(read_after > 0 ? read_after : 0), buffer);
        (void)fd;
        if (after >= 0) close(after);
        return 0;
    }

    fprintf(stderr, "unknown mode %s\n", mode);
    return 2;
}
