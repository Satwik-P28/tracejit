#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static volatile int stop = 0;
static volatile long links = 0, enoent = 0, other = 0, renames = 0, statmiss = 0;
static const char *dir;

static void *writer(void *arg) {
    char tmp[256], dst[256];
    snprintf(tmp, sizeof tmp, "%s/.w", dir);
    snprintf(dst, sizeof dst, "%s/out.txt", dir);
    while (!stop) {
        int fd = open(tmp, O_CREAT | O_EXCL | O_WRONLY, 0644);
        if (fd < 0) { continue; }
        if (write(fd, "XXXXXXXXXXXXXXXX", 16) != 16) { close(fd); unlink(tmp); continue; }
        close(fd);
        rename(tmp, dst);
        __sync_fetch_and_add(&renames, 1);
    }
    return NULL;
}

static void *linker(void *arg) {
    char src[256], bkp[256], bdir[256], owner[256];
    snprintf(bdir, sizeof bdir, "%s/.tracejit-restore-backup.%d.0.d", dir, (int)getpid());
    mkdir(bdir, 0700);
    snprintf(owner, sizeof owner, "%s/owner", bdir);
    int ofd = open(owner, O_CREAT | O_TRUNC | O_WRONLY, 0600);
    if (ofd >= 0) close(ofd);
    snprintf(src, sizeof src, "%s/out.txt", dir);
    int n = 0;
    while (!stop) {
        snprintf(bkp, sizeof bkp, "%s/%d", bdir, ++n);
        errno = 0;
        struct stat st;
        if (stat(src, &st) != 0) { __sync_fetch_and_add(&statmiss, 1); }
        if (linkat(AT_FDCWD, src, AT_FDCWD, bkp, 0) == 0) {
            __sync_fetch_and_add(&links, 1);
            unlink(bkp);
        } else if (errno == ENOENT) {
            __sync_fetch_and_add(&enoent, 1);
        } else {
            __sync_fetch_and_add(&other, 1);
        }
    }
    return NULL;
}

int main(int argc, char **argv) {
    dir = argv[1];
    double secs = argc > 2 ? atof(argv[2]) : 5.0;
    pthread_t a, b;
    pthread_create(&a, NULL, writer, NULL);
    pthread_create(&b, NULL, linker, NULL);
    struct timespec ts = { (time_t)secs, 0 };
    nanosleep(&ts, NULL);
    stop = 1;
    pthread_join(a, NULL); pthread_join(b, NULL);
    printf("renames=%ld links=%ld enoent=%ld statmiss=%ld other=%ld\n", renames, links, enoent, statmiss, other);
    return enoent ? 1 : 0;
}
