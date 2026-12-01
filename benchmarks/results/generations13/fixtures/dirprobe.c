/* Phase 13 directory-semantics fixture.
 *
 * One deterministic, allocation-free program with a configurable observation set, so the directory
 * experiment can vary one thing at a time:
 *
 *   --dir P        enumerate directory P
 *   --buf N        getdents64 buffer capacity (default 32768)
 *   --order sorted|kernel   hash names sorted, or in the order the kernel returned them
 *   --raw          hash every returned byte, including the alignment padding the kernel never
 *                  writes (this is the out-of-contract raw-record reader; see PHASE13_REPORT.md C)
 *   --prefill B    fill the buffer with byte B before each call (tests preinitialized padding)
 *   --partial N    stop after N getdents64 calls instead of reading to EOF
 *   --seek         lseek the directory back to zero after the first call
 *   --dup          dup the directory descriptor and read from the duplicate
 *   --deps P       comma-separated files to read (independent guards)
 *   --work N       deterministic multiplicative chain mixed into the digest
 *   --out P        output path
 *
 * The digest is printed as sixteen lowercase hex digits plus the consumed-file count, so the
 * payload size never varies with the configuration. Raw syscalls and static buffers keep the
 * fixture free of libc allocation, which on glibc 2.39 reads getrandom and would make every arm
 * ineligible for reuse for a reason that has nothing to do with directories.
 *
 * Build: cc -O2 -o dirprobe dirprobe.c
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#define MAX_NAMES 8192
#define NAME_BYTES 128

static unsigned long long digest = 1469598103934665603ULL;
static char names[MAX_NAMES][NAME_BYTES];
static char scratch[65536];
static char output[64];

static void mix(const void *bytes, size_t length) {
    const unsigned char *p = bytes;
    for (size_t i = 0; i < length; i++) {
        digest ^= p[i];
        digest *= 1099511628211ULL;
    }
}

static void mix_text(const char *text) { mix(text, strlen(text)); }

static size_t format_u64(unsigned long long value, char *out) {
    static const char digits[] = "0123456789abcdef";
    for (int i = 15; i >= 0; i--) {
        out[i] = digits[value & 0xf];
        value >>= 4;
    }
    return 16;
}

static long number(const char *text) {
    long value = 0;
    for (const char *p = text; *p; p++) value = value * 10 + (*p - '0');
    return value;
}

static void mix_file(const char *path) {
    int fd = (int)syscall(SYS_openat, AT_FDCWD, path, O_RDONLY, 0);
    if (fd < 0) {
        int error = 0;
        mix_text("absent");
        mix(&error, sizeof error);
        return;
    }
    char buffer[65536];
    long got;
    while ((got = syscall(SYS_read, fd, buffer, sizeof buffer)) > 0) {
        mix(buffer, (size_t)got);
    }
    syscall(SYS_close, fd);
    mix_text("|");
}

int main(int argc, char **argv) {
    const char *directory = NULL;
    const char *deps = NULL;
    const char *out = NULL;
    long capacity = 32768;
    long work = 1000;
    long partial = -1;
    long prefill = -1;
    int raw = 0;
    int seek = 0;
    int dup_fd = 0;
    int twice = 0;
    int grow = 0;
    int fork_child = 0;
    int stack_buffer = 0;
    int sorted = 1;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--dir") && i + 1 < argc) directory = argv[++i];
        else if (!strcmp(argv[i], "--buf") && i + 1 < argc) capacity = number(argv[++i]);
        else if (!strcmp(argv[i], "--order") && i + 1 < argc) sorted = strcmp(argv[++i], "kernel") == 0 ? 0 : 1;
        else if (!strcmp(argv[i], "--raw")) raw = 1;
        else if (!strcmp(argv[i], "--prefill") && i + 1 < argc) prefill = number(argv[++i]);
        else if (!strcmp(argv[i], "--partial") && i + 1 < argc) partial = number(argv[++i]);
        else if (!strcmp(argv[i], "--seek")) seek = 1;
        else if (!strcmp(argv[i], "--dup")) dup_fd = 1;
        else if (!strcmp(argv[i], "--twice")) twice = 1;
        else if (!strcmp(argv[i], "--grow")) grow = 1;
        else if (!strcmp(argv[i], "--fork")) fork_child = 1;
        else if (!strcmp(argv[i], "--stack")) stack_buffer = 1;
        else if (!strcmp(argv[i], "--deps") && i + 1 < argc) deps = argv[++i];
        else if (!strcmp(argv[i], "--work") && i + 1 < argc) work = number(argv[++i]);
        else if (!strcmp(argv[i], "--out") && i + 1 < argc) out = argv[++i];
        else return 2;
    }

    long consumed = 0;
    if (deps != NULL) {
        size_t length = strlen(deps);
        if (length >= sizeof scratch) length = sizeof scratch - 1;
        memcpy(scratch, deps, length);
        scratch[length] = '\0';
        char *cursor = scratch;
        while (cursor != NULL && *cursor != '\0') {
            char *comma = strchr(cursor, ',');
            if (comma != NULL) *comma = '\0';
            mix_file(cursor);
            consumed++;
            cursor = comma == NULL ? NULL : comma + 1;
        }
    }

    /* Uninitialized stack buffer: `getdents64` leaves the alignment padding inside a record as it
     * found it, so a raw-buffer digest then depends on stack garbage. Without `--stack` the
     * buffer is static and zero-initialized, which makes the same digest reproducible. */
    char stack_buf[32768];
    if (directory != NULL && fork_child) {
        /* Two processes enumerate the same open directory description. Which entries each sees
         * depends on scheduling, so no transcript can be replayed soundly; the engine must
         * refuse. The child's digest is discarded so the parent's output stays a parse of
         * whatever it happened to read. */
        int fd = (int)syscall(SYS_openat, AT_FDCWD, directory, O_RDONLY | O_DIRECTORY, 0);
        if (fd < 0) {
            mix_text("no-dir");
        } else {
            char *buffer = scratch;
            long got = syscall(SYS_getdents64, fd, buffer, 4096);
            if (got > 0) mix(buffer, (size_t)got);
            pid_t child = fork();
            if (child == 0) {
                while ((got = syscall(SYS_getdents64, fd, buffer, 4096)) > 0) {
                    mix(buffer, (size_t)got);
                }
                syscall(SYS_exit, 0);
            }
            while ((got = syscall(SYS_getdents64, fd, buffer, 4096)) > 0) {
                mix(buffer, (size_t)got);
            }
            if (child > 0) {
                int status = 0;
                syscall(SYS_wait4, child, &status, 0, 0);
            }
            syscall(SYS_close, fd);
        }
    } else if (directory != NULL) {
        char *buffer = stack_buffer ? stack_buf : scratch;
        long calls = 0;
        size_t count = 0;
        for (int pass = 0; pass < (twice ? 2 : 1); pass++) {
            int fd = (int)syscall(SYS_openat, AT_FDCWD, directory, O_RDONLY | O_DIRECTORY, 0);
            if (fd < 0) {
                mix_text("no-dir");
                break;
            }
            for (;;) {
                if (capacity <= 0 || capacity > (long)sizeof scratch) return 6;
                if (prefill >= 0) memset(buffer, (int)prefill, (size_t)capacity);
                long got = syscall(SYS_getdents64, fd, buffer, (unsigned long)capacity);
                if (got <= 0) break;
                calls++;
                if (grow) {
                    capacity *= 2;
                    if (capacity > (long)sizeof scratch) capacity = (long)sizeof scratch;
                }
                if (raw) {
                    mix(buffer, (size_t)got);
                } else {
                    long offset = 0;
                    while (offset < got && count < MAX_NAMES) {
                        unsigned short record_length;
                        memcpy(&record_length, buffer + offset + 16, sizeof record_length);
                        if (record_length < 19 || offset + record_length > got) break;
                        const char *name = buffer + offset + 19;
                        if (strcmp(name, ".") != 0 && strcmp(name, "..") != 0) {
                            size_t length = strlen(name);
                            if (length >= NAME_BYTES) length = NAME_BYTES - 1;
                            memcpy(names[count], name, length);
                            names[count][length] = '\0';
                            count++;
                        }
                        offset += record_length;
                    }
                }
                if (partial >= 0 && calls >= partial) break;
                if (seek && calls == 1) syscall(SYS_lseek, fd, 0, SEEK_SET);
                if (dup_fd && calls == 1) {
                    int copy = (int)syscall(SYS_dup, fd);
                    if (copy >= 0) fd = copy;
                }
            }
            syscall(SYS_close, fd);
        }
        if (!raw) {
            if (sorted) {
                    for (size_t i = 1; i < count; i++) {
                        char key[NAME_BYTES];
                        memcpy(key, names[i], NAME_BYTES);
                        size_t j = i;
                        while (j > 0 && strcmp(names[j - 1], key) > 0) {
                            memcpy(names[j], names[j - 1], NAME_BYTES);
                            j--;
                        }
                        memcpy(names[j], key, NAME_BYTES);
                    }
                }
            for (size_t i = 0; i < count; i++) {
                mix_text(names[i]);
                mix_text("\n");
            }
        }
    }

    /* Deterministic, non-eliminable computation whose result reaches the output. */
    {
        unsigned long long accumulator = 0x9e3779b97f4a7c15ULL;
        for (long i = 0; i < work; i++) {
            accumulator = accumulator * 6364136223846793005ULL + 1442695040888963407ULL;
        }
        mix(&accumulator, sizeof accumulator);
        digest ^= accumulator;
    }

    size_t length = format_u64(digest, output);
    output[length++] = ' ';
    {
        char digits[24];
        int at = 0;
        if (consumed == 0) digits[at++] = '0';
        while (consumed > 0 && at < (int)sizeof digits) {
            digits[at++] = (char)('0' + consumed % 10);
            consumed /= 10;
        }
        while (at > 0) output[length++] = digits[--at];
    }
    output[length++] = '\n';

    if (out != NULL) {
        int file = (int)syscall(SYS_openat, AT_FDCWD, out, O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (file >= 0) {
            syscall(SYS_write, file, output, length);
            syscall(SYS_close, file);
        }
    }
    syscall(SYS_write, 1, output, length);
    return 0;
}
