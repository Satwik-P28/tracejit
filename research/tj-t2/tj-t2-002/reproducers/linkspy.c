#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <unistd.h>

static int logfd = -1;

__attribute__((constructor)) static void init(void) {
    /* Log only in the supervisor. The traced child must make no write of its own, or that
       write becomes an observed output of the program under test. */
    char exe[512];
    ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
    if (n <= 0) return;
    exe[n] = 0;
    if (!strstr(exe, "tracejit")) return;
    const char *p = getenv("LINKSPY_LOG");
    if (!p) return;
    logfd = open(p, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
}

static void emit(const char *fmt, ...) {
    if (logfd < 0) return;
    char buf[1024];
    int n = 0;
    long tid = syscall(SYS_gettid);
    n += snprintf(buf, sizeof buf, "[%d/%ld] ", (int)getpid(), tid);
    va_list ap; va_start(ap, fmt);
    n += vsnprintf(buf + n, sizeof buf - n - 2, fmt, ap);
    va_end(ap);
    errno = 0;
    int saved = errno;
    buf[n++] = '\n';
    if (write(logfd, buf, n) < 0) { /* ignore */ }
    errno = saved;
}

static int interesting(const char *p) {
    return p && (strstr(p, "restore-backup") || strstr(p, "out.txt") || strstr(p, ".w"));
}
static int ok(const char *a, const char *b) { return interesting(a) || interesting(b); }

static int (*r_linkat)(int, const char *, int, const char *, int);
static int (*r_unlinkat)(int, const char *, int);
static int (*r_renameat)(int, const char *, int, const char *);
static int (*r_renameat2)(int, const char *, int, const char *, unsigned);
static int (*r_unlink)(const char *);
static int (*r_link)(const char *, const char *);
static int (*r_rename)(const char *, const char *);

#define RESOLVE(var, name) do { if (!var) var = dlsym(RTLD_NEXT, name); } while (0)

int linkat(int ofd, const char *old, int nfd, const char *new, int flags) {
    RESOLVE(r_linkat, "linkat");
    errno = 0;
    int rc = r_linkat(ofd, old, nfd, new, flags);
    int e = errno;
    if (ok(old, new)) emit("linkat(%s -> %s) = %d errno=%d %s", old, new, rc, e, rc ? strerror(e) : "ok");
    errno = e; return rc;
}
int link(const char *old, const char *new) {
    RESOLVE(r_link, "link");
    errno = 0;
    int rc = r_link(old, new);
    int e = errno;
    if (ok(old, new)) emit("link(%s -> %s) = %d errno=%d %s", old, new, rc, e, rc ? strerror(e) : "ok");
    errno = e; return rc;
}
int unlinkat(int dfd, const char *p, int flags) {
    RESOLVE(r_unlinkat, "unlinkat");
    errno = 0;
    int rc = r_unlinkat(dfd, p, flags);
    int e = errno;
    if (interesting(p)) emit("unlinkat(%s, flags=%d) = %d errno=%d %s", p, flags, rc, e, rc ? strerror(e) : "ok");
    errno = e; return rc;
}
int unlink(const char *p) {
    RESOLVE(r_unlink, "unlink");
    errno = 0;
    int rc = r_unlink(p);
    int e = errno;
    if (interesting(p)) emit("unlink(%s) = %d errno=%d %s", p, rc, e, rc ? strerror(e) : "ok");
    errno = e; return rc;
}
int renameat(int ofd, const char *old, int nfd, const char *new) {
    RESOLVE(r_renameat, "renameat");
    errno = 0;
    int rc = r_renameat(ofd, old, nfd, new);
    int e = errno;
    if (ok(old, new)) emit("renameat(%s -> %s) = %d errno=%d %s", old, new, rc, e, rc ? strerror(e) : "ok");
    errno = e; return rc;
}
int renameat2(int ofd, const char *old, int nfd, const char *new, unsigned flags) {
    RESOLVE(r_renameat2, "renameat2");
    if (!r_renameat2) { errno = ENOSYS; return -1; }
    errno = 0;
    int rc = r_renameat2(ofd, old, nfd, new, flags);
    int e = errno;
    if (ok(old, new)) emit("renameat2(%s -> %s, flags=%u) = %d errno=%d %s", old, new, flags, rc, e, rc ? strerror(e) : "ok");
    errno = e; return rc;
}
int rename(const char *old, const char *new) {
    RESOLVE(r_rename, "rename");
    errno = 0;
    int rc = r_rename(old, new);
    int e = errno;
    if (ok(old, new)) emit("rename(%s -> %s) = %d errno=%d %s", old, new, rc, e, rc ? strerror(e) : "ok");
    errno = e; return rc;
}
