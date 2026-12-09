/* TJ-Q002 research-only state launcher.
 *
 * Constructs the modelled initial process state and execs the command under test, so that the
 * traced process itself starts with the declared umask and, when the sequence names a slot, with
 * one shared open file description on file descriptors 3 and 4. Doing it here rather than with the
 * harness's preexec hook avoids the Python subprocess error pipe, which occupies fd 3 in the child.
 *
 *   state_launcher <umask_octal> <slots:00|10|01|11> <access:r|w> <orphan:0|1> <dest_mode|-> -- cmd...
 *
 * orphan=1 reproduces TJ-R001's orphaned description: the description is opened, the path entry is
 * unlinked, and a fresh entry with the same content and mode is created, so the description names an
 * unlinked inode. build: cc -O2 -Wall -Wextra -Werror -o state_launcher state_launcher.c
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static const char PAYLOAD[] = "payload";

static void fail(const char *what)
{
    fprintf(stderr, "state_launcher: %s: %s\n", what, strerror(errno));
    _exit(120);
}

int main(int argc, char **argv)
{
    if (argc < 8 || strcmp(argv[6], "--") != 0) {
        fprintf(stderr,
                "usage: %s <umask> <slots> <access> <orphan> <dest_mode|-> -- cmd...\n", argv[0]);
        return 2;
    }
    const char *umask_text = argv[1];
    const char *slots = argv[2];
    const char *access = argv[3];
    int orphan = atoi(argv[4]);
    const char *dest_mode_text = argv[5];
    char **command = argv + 7;

    if (strlen(slots) != 2 || (access[0] != 'r' && access[0] != 'w')) {
        fail("bad state specification");
    }

    mode_t mask = (mode_t)strtol(umask_text, NULL, 8);
    umask(mask);

    int any_open = (slots[0] == '1' || slots[1] == '1');
    if (any_open) {
        int flags = access[0] == 'w' ? O_WRONLY : O_RDONLY;
        int opened = open("dest", flags);
        if (opened < 0) {
            fail("open dest");
        }
        int base = fcntl(opened, F_DUPFD, 10);
        if (base < 0) {
            fail("move description");
        }
        close(opened);
        if (orphan) {
            mode_t mode = 0;
            if (dest_mode_text[0] != '-') {
                mode = (mode_t)strtol(dest_mode_text, NULL, 8);
            }
            if (unlink("dest") != 0) {
                fail("unlink dest");
            }
            int created = open("dest", O_WRONLY | O_CREAT | O_EXCL, 0600);
            if (created < 0) {
                fail("recreate dest");
            }
            if (write(created, PAYLOAD, sizeof PAYLOAD - 1) != (ssize_t)(sizeof PAYLOAD - 1)) {
                fail("write dest");
            }
            close(created);
            if (dest_mode_text[0] != '-' && chmod("dest", mode) != 0) {
                fail("chmod dest");
            }
        }
        for (int slot = 0; slot < 2; slot++) {
            if (slots[slot] == '1') {
                int target = slot == 0 ? 3 : 4;
                if (dup2(base, target) < 0) {
                    fail("dup2 slot");
                }
                if (fcntl(target, F_SETFD, 0) < 0) {
                    fail("clear close-on-exec");
                }
            }
        }
        close(base);
    }

    execv(command[0], command);
    fail("exec");
    return 127;
}
