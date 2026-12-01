/* Phase 12 Group S mechanism fixture.
 *
 * A deliberately small, deterministic workload whose observable dependencies are known exactly:
 *
 *   digest = FNV-1a over the bytes of every --deps entry, in the order given,
 *            plus the config file's bytes (if it exists),
 *            plus the probed path's bytes (if it exists),
 *            plus the sorted names of the --enum directory,
 *            plus how long the --work loop ran.
 *
 * The point is not the hash. The point is that the fixture's dependency set is small, explicit and
 * independent of the workspace size, so "actually consumed files" can be held constant while the
 * workspace around them grows. That is the regime in which discovery has something to gain over a
 * conservative declaration, and it must also be measured where it has nothing to gain.
 *
 * Allocation discipline (measured, not stylistic): on this host glibc 2.39's malloc path reads
 * `getrandom`, so any program that allocates is classified `Nondeterministic` by TraceJIT and can
 * never be reused without an audited contract. A fixture built with `strdup`, `fopen` or `opendir`
 * therefore measures the classifier, not the mechanism. This file uses raw syscalls, static
 * buffers and no libc allocation at all, which keeps it `GUARDED` and makes the arm comparison
 * about dependency precision. A statically linked build is also ineligible for the same reason
 * (static glibc startup seeds its own guard), so the fixture is built dynamically.
 *
 * Build: cc -O2 -o workload workload.c
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#define MAX_NAMES 4096
#define NAME_BYTES 256

static unsigned long long digest = 1469598103934665603ULL;
static char names[MAX_NAMES][NAME_BYTES];
static char scratch[8192];

static void mix(const void *bytes, size_t len) {
    const unsigned char *p = bytes;
    for (size_t i = 0; i < len; i++) {
        digest ^= p[i];
        digest *= 1099511628211ULL;
    }
}

static void mix_text(const char *text) { mix(text, strlen(text)); }

/* Sixteen lowercase hex digits, no libc formatting. */
static size_t format_u64(unsigned long long value, char *out) {
    static const char digits[] = "0123456789abcdef";
    for (int i = 15; i >= 0; i--) {
        out[i] = digits[value & 0xf];
        value >>= 4;
    }
    return 16;
}

static void mix_file(const char *path) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) {
        /* A failed open is itself an observation; mix the errno so "absent" and "unreadable" are
         * different results rather than silently equal. */
        int value = errno;
        mix_text("absent");
        mix(&value, sizeof value);
        return;
    }
    char buffer[65536];
    ssize_t n;
    while ((n = read(fd, buffer, sizeof buffer)) > 0) {
        mix(buffer, (size_t)n);
    }
    close(fd);
    mix_text("|");
}

/* Sorted directory names, through getdents64: `opendir` would allocate. */
static void mix_directory(const char *path) {
    int fd = open(path, O_RDONLY | O_DIRECTORY);
    if (fd < 0) {
        mix_text("no-dir");
        return;
    }
    size_t count = 0;
    char buffer[32768];
    for (;;) {
        long got = syscall(SYS_getdents64, fd, buffer, sizeof buffer);
        if (got <= 0) {
            break;
        }
        long offset = 0;
        while (offset < got && count < MAX_NAMES) {
            /* struct linux_dirent64: ino(8) off(8) reclen(2) type(1) name... */
            unsigned short record_length;
            memcpy(&record_length, buffer + offset + 16, sizeof record_length);
            const char *name = buffer + offset + 19;
            if (strcmp(name, ".") != 0 && strcmp(name, "..") != 0) {
                size_t length = strlen(name);
                if (length >= NAME_BYTES) {
                    length = NAME_BYTES - 1;
                }
                memcpy(names[count], name, length);
                names[count][length] = '\0';
                count++;
            }
            offset += record_length;
        }
    }
    close(fd);
    /* Insertion sort: `qsort` would allocate nothing, but keeping libc out of the loop makes the
     * eligibility of this fixture independent of libc internals. */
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
    for (size_t i = 0; i < count; i++) {
        mix_text(names[i]);
        mix_text("\n");
    }
}

static const char *parent_of(const char *path) {
    static char buffer[1024];
    size_t length = strlen(path);
    if (length >= sizeof buffer) {
        length = sizeof buffer - 1;
    }
    memcpy(buffer, path, length);
    buffer[length] = '\0';
    char *slash = strrchr(buffer, '/');
    if (slash == NULL) {
        return ".";
    }
    if (slash == buffer) {
        return "/";
    }
    *slash = '\0';
    return buffer;
}

int main(int argc, char **argv) {
    const char *deps = NULL;
    const char *config = NULL;
    const char *probe = NULL;
    const char *enumerate = NULL;
    const char *output = NULL;
    long work = 1000;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--deps") == 0 && i + 1 < argc) {
            deps = argv[++i];
        } else if (strcmp(argv[i], "--config") == 0 && i + 1 < argc) {
            config = argv[++i];
        } else if (strcmp(argv[i], "--probe") == 0 && i + 1 < argc) {
            probe = argv[++i];
        } else if (strcmp(argv[i], "--enum") == 0 && i + 1 < argc) {
            enumerate = argv[++i];
        } else if (strcmp(argv[i], "--work") == 0 && i + 1 < argc) {
            work = strtol(argv[++i], NULL, 10);
        } else if (strcmp(argv[i], "--out") == 0 && i + 1 < argc) {
            output = argv[++i];
        } else {
            return 2;
        }
    }

    long consumed = 0;
    if (deps != NULL) {
        size_t length = strlen(deps);
        if (length >= sizeof scratch) {
            length = sizeof scratch - 1;
        }
        memcpy(scratch, deps, length);
        scratch[length] = '\0';
        char *cursor = scratch;
        while (cursor != NULL && *cursor != '\0') {
            char *comma = strchr(cursor, ',');
            if (comma != NULL) {
                *comma = '\0';
            }
            mix_file(cursor);
            consumed++;
            cursor = comma == NULL ? NULL : comma + 1;
        }
    }

    /* Branch selection reads the config file and then consumes one branch-specific input, so a
     * changed selector changes both the observation set and the result. */
    if (config != NULL) {
        mix_file(config);
        int fd = open(config, O_RDONLY);
        if (fd >= 0) {
            char text[4096];
            ssize_t got = read(fd, text, sizeof text - 1);
            close(fd);
            if (got > 0) {
                text[got] = '\0';
                if (strstr(text, "mode=b") != NULL) {
                    char branch[1200];
                    const char *parent = parent_of(config);
                    size_t base = strlen(parent);
                    memcpy(branch, parent, base);
                    memcpy(branch + base, "/.branch-b-input", 17);
                    branch[base + 16] = '\0';
                    mix_file(branch);
                    digest ^= 0xB000000000000000ULL;
                } else {
                    digest ^= 0xA000000000000000ULL;
                }
            }
        }
    }
    if (probe != NULL) {
        /* A negative observation: absent is a recorded fact, and the command's result changes when
         * a previously missing path appears. */
        struct stat status;
        if (stat(probe, &status) == 0) {
            mix_file(probe);
            digest ^= 0x0000000000000001ULL;
        } else {
            mix_text("missing");
        }
    }
    if (enumerate != NULL) {
        mix_directory(enumerate);
    }
    /* Pure multiplicative chain: the oracle computes it as one modular power, so an invocation
     * can be made expensive to execute and free to predict. A loop the reference cannot close
     * formally would either cap the workload's computational intensity at what Python can redo
     * per invocation, or force the oracle to re-execute the fixture, which is not an independent
     * check of anything. */
    for (long i = 0; i < work; i++) {
        digest *= 1099511628211ULL;
    }

    char text[256];
    char hex[17];
    format_u64(digest, hex);
    hex[16] = '\0';
    /* Decimal for the counter: `snprintf` writes into a caller buffer and allocates nothing, which
     * is the property this fixture needs (see the allocation note at the top). */
    int length = snprintf(text, sizeof text, "digest=%s\nconsumed=%ld\n", hex, consumed);
    if (length <= 0 || (size_t)length >= sizeof text) {
        return 6;
    }
    if (write(STDOUT_FILENO, text, (size_t)length) != (ssize_t)length) {
        return 3;
    }
    if (output != NULL) {
        int fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (fd < 0) {
            return 4;
        }
        char artifact[64];
        int artifact_length = snprintf(artifact, sizeof artifact, "digest=%s\n", hex);
        if (artifact_length <= 0) {
            close(fd);
            return 6;
        }
        if (write(fd, artifact, (size_t)artifact_length) != (ssize_t)artifact_length) {
            close(fd);
            return 5;
        }
        close(fd);
    }
    return 0;
}
