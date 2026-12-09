/* TJ-Q002 research-only fixture adapter.
 *
 * Performs one TJ-R001 modelled operation sequence on the destination entry "dest" in the current
 * working directory, then prints the model's intermediate observation as deterministic JSON:
 *
 *   {"events":[[ret,"EACCES"|null,mode_after_stat|null], ...],
 *    "present":true|false,"final_mode":"0o644"|null}
 *
 * The initial state (parent mode, destination, umask, inherited slots 3 and 4) is established by the
 * harness *outside* the traced command, so the command line is identical for every state of a pair.
 * Descriptor slot 0 is file descriptor 3; slot 1 is file descriptor 4. The child variant of
 * child_create666 is a separate command (`child_create666_newmask`) because the child's mask is
 * program behaviour, not state.
 *
 * Build: cc -O2 -Wall -Wextra -Werror -o state_adapter state_adapter.c
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#include <string.h>

#define DEST "dest"
#define SRC "src"
#define SLOT_FD(slot) ((slot) == 0 ? 3 : 4)

static int event_count;
static int event_ret[8];
static const char *event_err[8];
static int event_mode[8];
static int event_has_mode[8];

static const char *err_name(int value)
{
    switch (value) {
    case EACCES: return "EACCES";
    case EEXIST: return "EEXIST";
    case ENOENT: return "ENOENT";
    case EBADF: return "EBADF";
    case EISDIR: return "EISDIR";
    case ENOTDIR: return "ENOTDIR";
    case EPERM: return "EPERM";
    case EINVAL: return "EINVAL";
    case EROFS: return "EROFS";
    case ENAMETOOLONG: return "ENAMETOOLONG";
    case ELOOP: return "ELOOP";
    case ENOSPC: return "ENOSPC";
    case EMFILE: return "EMFILE";
    case ENFILE: return "ENFILE";
    case ENOBUFS: return "ENOBUFS";
    default: return "EOTHER";
    }
}

static void record(int ret, int err, int has_mode, int mode)
{
    if (event_count >= 8) {
        fprintf(stderr, "too many events\n");
        exit(2);
    }
    event_ret[event_count] = ret;
    event_err[event_count] = ret == 0 ? NULL : err_name(err);
    event_has_mode[event_count] = has_mode;
    event_mode[event_count] = mode;
    event_count++;
}

static int file_mode(const char *path)
{
    struct stat status;
    if (stat(path, &status) != 0) {
        return -1;
    }
    return (int)(status.st_mode & 07777);
}

static void do_open_flags(int flags, int mode)
{
    int fd = open(DEST, flags, (mode_t)mode);
    if (fd < 0) {
        record(-1, errno, 0, 0);
        return;
    }
    close(fd);
    record(0, 0, 0, 0);
}

static void do_stat(void)
{
    struct stat status;
    if (stat(DEST, &status) != 0) {
        record(-1, errno, 0, 0);
        return;
    }
    record(0, 0, 1, (int)(status.st_mode & 07777));
}

static void do_chmod(int mode)
{
    if (chmod(DEST, (mode_t)mode) != 0) {
        record(-1, errno, 0, 0);
        return;
    }
    record(0, 0, 0, 0);
}

static void do_unlink(void)
{
    if (unlink(DEST) != 0) {
        record(-1, errno, 0, 0);
        return;
    }
    record(0, 0, 0, 0);
}

static void do_rename(int mode)
{
    int fd = open(SRC, O_WRONLY | O_CREAT | O_EXCL, (mode_t)mode);
    if (fd < 0) {
        record(-1, errno, 0, 0);
        return;
    }
    close(fd);
    if (rename(SRC, DEST) != 0) {
        record(-1, errno, 0, 0);
        unlink(SRC);
        return;
    }
    record(0, 0, 0, 0);
}

static void do_write_slot(int slot)
{
    char byte = 'x';
    ssize_t written = write(SLOT_FD(slot), &byte, 1);
    if (written < 0) {
        record(-1, errno, 0, 0);
        return;
    }
    record(0, 0, 0, 0);
}

static void do_fchmod_slot(int mode, int slot)
{
    if (fchmod(SLOT_FD(slot), (mode_t)mode) != 0) {
        record(-1, errno, 0, 0);
        return;
    }
    record(0, 0, 0, 0);
}

static void do_close_slot(int slot)
{
    if (close(SLOT_FD(slot)) != 0) {
        record(-1, errno, 0, 0);
        return;
    }
    record(0, 0, 0, 0);
}

static void do_child_create(int mode, int new_mask)
{
    int pipe_fds[2];
    if (pipe(pipe_fds) != 0) {
        record(-1, errno, 0, 0);
        return;
    }
    pid_t pid = fork();
    if (pid < 0) {
        record(-1, errno, 0, 0);
        close(pipe_fds[0]);
        close(pipe_fds[1]);
        return;
    }
    if (pid == 0) {
        int child_errno = 0;
        close(pipe_fds[0]);
        if (new_mask) {
            umask(077);
        }
        int fd = open(DEST, O_WRONLY | O_CREAT, (mode_t)mode);
        if (fd < 0) {
            child_errno = errno;
        } else {
            close(fd);
        }
        if (write(pipe_fds[1], &child_errno, sizeof child_errno) != sizeof child_errno) {
            _exit(3);
        }
        close(pipe_fds[1]);
        _exit(0);
    }
    close(pipe_fds[1]);
    int child_errno = -1;
    ssize_t got = read(pipe_fds[0], &child_errno, sizeof child_errno);
    close(pipe_fds[0]);
    int status = 0;
    waitpid(pid, &status, 0);
    if (got != (ssize_t)sizeof child_errno) {
        record(-1, EIO, 0, 0);
        return;
    }
    if (child_errno == 0) {
        record(0, 0, 0, 0);
    } else {
        record(-1, child_errno, 0, 0);
    }
}

int main(int argc, char **argv)
{
    if (argc != 2) {
        fprintf(stderr, "usage: %s <sequence>\n", argv[0]);
        return 2;
    }
    const char *sequence = argv[1];

    if (strcmp(sequence, "create666") == 0) {
        do_open_flags(O_WRONLY | O_CREAT, 0666);
    } else if (strcmp(sequence, "create600") == 0) {
        do_open_flags(O_WRONLY | O_CREAT, 0600);
    } else if (strcmp(sequence, "create_excl666") == 0) {
        do_open_flags(O_WRONLY | O_CREAT | O_EXCL, 0666);
    } else if (strcmp(sequence, "create_trunc666") == 0) {
        do_open_flags(O_WRONLY | O_CREAT | O_TRUNC, 0666);
    } else if (strcmp(sequence, "open_w") == 0) {
        do_open_flags(O_WRONLY, 0);
    } else if (strcmp(sequence, "open_r") == 0) {
        do_open_flags(O_RDONLY, 0);
    } else if (strcmp(sequence, "stat") == 0) {
        do_stat();
    } else if (strcmp(sequence, "chmod600") == 0) {
        do_chmod(0600);
    } else if (strcmp(sequence, "chmod644") == 0) {
        do_chmod(0644);
    } else if (strcmp(sequence, "unlink") == 0) {
        do_unlink();
    } else if (strcmp(sequence, "rename_over666") == 0) {
        do_rename(0666);
    } else if (strcmp(sequence, "write_fd1") == 0) {
        do_write_slot(0);
    } else if (strcmp(sequence, "write_fd2") == 0) {
        do_write_slot(1);
    } else if (strcmp(sequence, "fchmod_fd600_1") == 0) {
        do_fchmod_slot(0600, 0);
    } else if (strcmp(sequence, "fchmod_fd600_2") == 0) {
        do_fchmod_slot(0600, 1);
    } else if (strcmp(sequence, "close_fd1") == 0) {
        do_close_slot(0);
    } else if (strcmp(sequence, "close_fd2") == 0) {
        do_close_slot(1);
    } else if (strcmp(sequence, "create666_chmod600") == 0) {
        do_open_flags(O_WRONLY | O_CREAT, 0666);
        do_chmod(0600);
    } else if (strcmp(sequence, "stat_chmod600") == 0) {
        do_stat();
        do_chmod(0600);
    } else if (strcmp(sequence, "create666_stat") == 0) {
        do_open_flags(O_WRONLY | O_CREAT, 0666);
        do_stat();
    } else if (strcmp(sequence, "chmod600_create_trunc666") == 0) {
        do_chmod(0600);
        do_open_flags(O_WRONLY | O_CREAT | O_TRUNC, 0666);
    } else if (strcmp(sequence, "rename_over666_stat") == 0) {
        do_rename(0666);
        do_stat();
    } else if (strcmp(sequence, "create666_open_w") == 0) {
        do_open_flags(O_WRONLY | O_CREAT, 0666);
        do_open_flags(O_WRONLY, 0);
    } else if (strcmp(sequence, "child_create666") == 0) {
        do_child_create(0666, 0);
    } else if (strcmp(sequence, "child_create666_newmask") == 0) {
        do_child_create(0666, 1);
    } else {
        fprintf(stderr, "unknown sequence: %s\n", sequence);
        return 2;
    }

    int final_mode = file_mode(DEST);
    char output[4096];
    size_t used = 0;
    used += (size_t)snprintf(output + used, sizeof output - used, "{\"events\":[");
    for (int index = 0; index < event_count; index++) {
        if (index) {
            used += (size_t)snprintf(output + used, sizeof output - used, ",");
        }
        used += (size_t)snprintf(output + used, sizeof output - used, "[%d,", event_ret[index]);
        if (event_err[index] == NULL) {
            used += (size_t)snprintf(output + used, sizeof output - used, "null");
        } else {
            used += (size_t)snprintf(output + used, sizeof output - used, "\"%s\"", event_err[index]);
        }
        if (event_has_mode[index]) {
            used += (size_t)snprintf(output + used, sizeof output - used, ",%d", event_mode[index]);
        } else {
            used += (size_t)snprintf(output + used, sizeof output - used, ",null");
        }
        used += (size_t)snprintf(output + used, sizeof output - used, "]");
    }
    used += (size_t)snprintf(output + used, sizeof output - used, "],\"present\":%s,\"final_mode\":",
                             final_mode >= 0 ? "true" : "false");
    if (final_mode >= 0) {
        used += (size_t)snprintf(output + used, sizeof output - used, "\"0o%o\"", final_mode);
    } else {
        used += (size_t)snprintf(output + used, sizeof output - used, "null");
    }
    used += (size_t)snprintf(output + used, sizeof output - used, "}\n");
    size_t written_total = 0;
    while (written_total < used) {
        ssize_t written = write(1, output + written_total, used - written_total);
        if (written <= 0) {
            return 3;
        }
        written_total += (size_t)written;
    }
    return 0;
}
