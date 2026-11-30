/*
 * Deterministic research workload for the immutable-generations experiment.
 *
 * Reads one input path (a regular file or a directory tree) and writes a digest
 * report to argv[2].  The traversal order is sorted so the observation is a pure
 * function of the input tree: no clock, no entropy, no process identity.
 *
 * It exists so the adversarial suite can exercise file content, file metadata,
 * directory entries, symbolic links and hard links in one command that TraceJIT
 * classifies GUARDED under --contract allocator-entropy-v1.
 *
 * Build: cc -O2 -o genwalk workload.c
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static unsigned long long digest = 1469598103934665603ULL;

static void mix(const void *bytes, size_t len) {
    const unsigned char *p = bytes;
    for (size_t i = 0; i < len; i++) {
        digest ^= p[i];
        digest *= 1099511628211ULL;
    }
}

static void mix_text(const char *text) { mix(text, strlen(text)); }

static int compare_names(const void *a, const void *b) {
    return strcmp(*(char *const *)a, *(char *const *)b);
}

static int walk(const char *path, const char *relative) {
    struct stat st;
    if (lstat(path, &st) != 0) return 1;

    if (S_ISLNK(st.st_mode)) {
        char target[PATH_MAX];
        ssize_t n = readlink(path, target, sizeof target - 1);
        if (n < 0) return 1;
        target[n] = '\0';
        mix_text("L"); mix_text(relative); mix(target, (size_t)n);
        return 0;
    }
    if (S_ISDIR(st.st_mode)) {
        mix_text("D"); mix_text(relative); mix(&st.st_mode, sizeof st.st_mode);
        DIR *dir = opendir(path);
        if (!dir) return 1;
        char **names = NULL;
        size_t count = 0, capacity = 0;
        struct dirent *entry;
        while ((entry = readdir(dir)) != NULL) {
            if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) continue;
            if (count == capacity) {
                capacity = capacity ? capacity * 2 : 32;
                char **grown = realloc(names, capacity * sizeof *names);
                if (!grown) { closedir(dir); return 1; }
                names = grown;
            }
            names[count] = strdup(entry->d_name);
            if (!names[count]) { closedir(dir); return 1; }
            count++;
        }
        closedir(dir);
        qsort(names, count, sizeof *names, compare_names);
        int failed = 0;
        for (size_t i = 0; i < count && !failed; i++) {
            char child[PATH_MAX];
            char child_relative[PATH_MAX];
            if (snprintf(child, sizeof child, "%s/%s", path, names[i]) >= (int)sizeof child ||
                snprintf(child_relative, sizeof child_relative, "%s/%s", relative,
                         names[i]) >= (int)sizeof child_relative) {
                failed = 1;
            } else {
                failed = walk(child, child_relative);
            }
            free(names[i]);
        }
        free(names);
        return failed;
    }
    if (S_ISREG(st.st_mode)) {
        mix_text("F"); mix_text(relative);
        mix(&st.st_mode, sizeof st.st_mode);
        mix(&st.st_size, sizeof st.st_size);
        mix(&st.st_mtime, sizeof st.st_mtime);
        FILE *file = fopen(path, "rb");
        if (!file) return 1;
        unsigned char buffer[65536];
        size_t n;
        while ((n = fread(buffer, 1, sizeof buffer, file)) > 0) mix(buffer, n);
        fclose(file);
        return 0;
    }
    mix_text("O"); mix_text(relative); mix(&st.st_mode, sizeof st.st_mode);
    return 0;
}

int main(int argc, char **argv) {
    if (argc != 3) {
        fprintf(stderr, "usage: %s <input-path> <output-path>\n", argv[0]);
        return 2;
    }
    /* Hash tree-relative names, never the caller's absolute path: the observation must be a
     * function of the tree, or an oracle in another directory cannot be compared. */
    int failed = walk(argv[1], ".");
    FILE *out = fopen(argv[2], "wb");
    if (!out) {
        fprintf(stderr, "cannot open %s: %s\n", argv[2], strerror(errno));
        return 3;
    }
    fprintf(out, "fnv=%016llx\n", digest);
    fclose(out);
    printf("fnv=%016llx\n", digest);
    return failed ? 1 : 0;
}
