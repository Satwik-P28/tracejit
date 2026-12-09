#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <locale.h>
#include <netdb.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/uio.h>
#include <sys/syscall.h>
#include <sys/sysinfo.h>
#include <sys/types.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>
#include <stdint.h>

static void join_path(char *destination, size_t capacity, const char *root,
                      const char *name) {
  if (snprintf(destination, capacity, "%s/%s", root, name) >= (int)capacity) {
    exit(90);
  }
}

static void copy_file(const char *input, const char *output) {
  char buffer[4096];
  int source = open(input, O_RDONLY);
  if (source < 0) exit(91);
  int destination = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
  if (destination < 0) {
    close(source);
    exit(91);
  }
  ssize_t count;
  while ((count = read(source, buffer, sizeof(buffer))) > 0) {
    ssize_t offset = 0;
    while (offset < count) {
      ssize_t written = write(destination, buffer + offset, count - offset);
      if (written <= 0) {
        close(source);
        close(destination);
        exit(92);
      }
      offset += written;
    }
  }
  close(source);
  close(destination);
  if (count < 0) exit(92);
}

static void network_write(void) {
  int fd = socket(AF_INET, SOCK_DGRAM, 0);
  struct sockaddr_in address = {.sin_family = AF_INET,
                                .sin_port = htons(9),
                                .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
  if (fd >= 0) {
    connect(fd, (struct sockaddr *)&address, sizeof(address));
    send(fd, "x", 1, 0);
    close(fd);
  }
}

static void *thread_noop(void *unused) {
  (void)unused;
  return NULL;
}

int main(int argc, char **argv) {
  const char *name;
  const char *root;
  if (argc == 4 && !strcmp(argv[1], "script_interpreter")) {
    name = "plain_file_read";
    root = argv[3];
  } else if (argc == 3) {
    name = argv[1];
    root = argv[2];
  } else {
    return 89;
  }
  char input[4096], output[4096], second[4096];
  join_path(input, sizeof(input), root, "input.txt");
  join_path(output, sizeof(output), root, "output.txt");
  join_path(second, sizeof(second), root, "second.txt");

  if (!strcmp(name, "replace_output")) {
    // The compiler pattern: remove the previous result, then create the new one. The bytes that
    // existed before the unlink cannot reach the final state, so a record for this execution must
    // not depend on them.
    if (unlink(output) != 0 && errno != ENOENT) return 1;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "rename_aside_recreate")) {
    // Move the previous result aside, then recreate the path. The bytes that were moved to
    // second.txt are the pre-state of output.txt, so they are still visible in the filesystem this
    // execution leaves behind even though output.txt itself is recreated from scratch.
    if (rename(output, second) != 0) return 1;
    int fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 2;
    int written = write(fd, "fresh\n", 6) == 6 ? 0 : 3;
    if (close(fd) != 0) return 4;
    return written;
  }
  if (!strcmp(name, "failed_unlink_directory")) {
    // unlink(2) on a directory fails with EISDIR. The failure is not a mutation, and its path is
    // still whatever it was, so the execution must not be replayed from a guess.
    if (unlink(root) == 0) return 2;
    if (errno != EISDIR) return 3;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "failed_rename_missing")) {
    char missing[4096];
    join_path(missing, sizeof(missing), root, "absent.txt");
    if (rename(missing, output) == 0) return 2;
    if (errno != ENOENT) return 3;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "partial_then_exit")) {
    // Remove the previous result and die before recreating it. The execution ends with the path
    // absent, so the bytes it removed stay part of what it did.
    if (unlink(output) != 0) return 1;
    _exit(9);
  }
  if (!strcmp(name, "delete_create_delete")) {
    if (unlink(output) != 0 && errno != ENOENT) return 1;
    int fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 2;
    int written = write(fd, "middle\n", 7) == 7 ? 0 : 3;
    if (close(fd) != 0) return 4;
    if (written != 0) return written;
    return unlink(output);
  }
  if (!strcmp(name, "multiple_writes")) {
    if (unlink(output) != 0 && errno != ENOENT) return 1;
    int fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 2;
    if (write(fd, "first\n", 6) != 6 || close(fd) != 0) return 3;
    fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 4;
    if (write(fd, "second\n", 7) != 7) {
      close(fd);
      return 5;
    }
    return close(fd) != 0;
  }
  if (!strcmp(name, "rename_over_existing")) {
    // The destination's own bytes are replaced by the rename, so they are not an input. The
    // source's bytes are, because they become the destination.
    return rename(input, output);
  }
  if (!strcmp(name, "read_then_replace")) {
    // A genuine program read of the previous result, then the compiler pattern. The bytes the
    // program observed steer what it writes, so they must stay guarded even though the path is
    // re-created below.
    char buffer[4096] = {0};
    int fd = open(output, O_RDONLY);
    if (fd < 0) return 1;
    ssize_t count = read(fd, buffer, sizeof(buffer));
    close(fd);
    if (count < 0) return 2;
    if (unlink(output) != 0) return 3;
    int out = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (out < 0) return 4;
    if (count > 0 && write(out, buffer, (size_t)count) != count) {
      close(out);
      return 5;
    }
    return close(out) != 0;
  }
  if (!strcmp(name, "symlink_delete_recreate")) {
    // The pre-state of the path is a symbolic link, which the tracer refuses to describe with a
    // content fingerprint. Replacing the link name with a regular file must not be replayed from
    // that refusal.
    if (unlink(output) != 0 && errno != ENOENT) return 1;
    int fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 2;
    if (write(fd, "fresh\n", 6) != 6) {
      close(fd);
      return 3;
    }
    return close(fd) != 0;
  }
  if (!strcmp(name, "delete_recreate")) {
    // Remove the previous result and put a new one in its place. Used both for the plain
    // compiler pattern and, with a `twin.txt` hard link prepared by the harness, to check that a
    // replay does not disturb the other name that shares the inode.
    if (unlink(output) != 0 && errno != ENOENT) return 1;
    int fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 2;
    if (write(fd, "fresh\n", 6) != 6) {
      close(fd);
      return 3;
    }
    return close(fd) != 0;
  }
  if (!strcmp(name, "delete_only")) {
    // A terminal deletion: the result *is* the absence of the path, so the bytes removed by the
    // unlink stay part of what this execution observed.
    return unlink(output) == 0 || errno == ENOENT ? 0 : 1;
  }
  if (!strcmp(name, "vdso_clock")) {
    struct timespec spec;
    struct timeval wall;
    if (clock_gettime(CLOCK_REALTIME, &spec) != 0) return 1;
    if (clock_gettime(CLOCK_MONOTONIC, &spec) != 0) return 1;
    if (gettimeofday(&wall, NULL) != 0) return 1;
    if (time(NULL) == (time_t)-1) return 1;
    return 0;
  }
  if (!strcmp(name, "clock_realtime") || !strcmp(name, "clock_monotonic")) {
    struct timespec value;
    int clock = !strcmp(name, "clock_realtime") ? CLOCK_REALTIME : CLOCK_MONOTONIC;
    return syscall(SYS_clock_gettime, clock, &value) < 0;
  }
  if (!strcmp(name, "getrandom")) {
    unsigned char value;
    return syscall(SYS_getrandom, &value, sizeof(value), 0) < 0;
  }
  if (!strcmp(name, "getrandom_nonblock_stack")) {
    // The shape the audited allocator probe uses, issued by application code into a stack buffer.
    // No contract may admit this: the destination is not a runtime library's private data, and a
    // stack value can be copied anywhere. It does not print the bytes, so the classification
    // cannot be explained by an observable output; the effect itself is what must refuse.
    unsigned char value[8];
    if (syscall(SYS_getrandom, value, sizeof value, GRND_NONBLOCK) != (long)sizeof value) return 1;
    return 0;
  }
  if (!strcmp(name, "urandom")) {
    int fd = open("/dev/urandom", O_RDONLY);
    unsigned char value;
    int result = read(fd, &value, sizeof(value));
    close(fd);
    return result != 1;
  }
  if (!strcmp(name, "network_connect") || !strcmp(name, "network_send") ||
      !strcmp(name, "dns_lookup")) {
    network_write();
    return 0;
  }
  if (!strcmp(name, "unix_socket")) {
    int pair[2];
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0) {
      send(pair[0], "x", 1, 0);
      close(pair[0]);
      close(pair[1]);
    }
    return 0;
  }
  if (!strcmp(name, "mmap_shared_write") || !strcmp(name, "mmap_shared_mprotect")) {
    int fd = open(input, O_RDWR);
    if (fd < 0) return 1;
    int prot = !strcmp(name, "mmap_shared_write") ? PROT_READ | PROT_WRITE : PROT_READ;
    void *mapping = mmap(NULL, 4096, prot, MAP_SHARED, fd, 0);
    if (mapping == MAP_FAILED) {
      close(fd);
      return 1;
    }
    if (!strcmp(name, "mmap_shared_mprotect") &&
        mprotect(mapping, 4096, PROT_READ | PROT_WRITE) != 0) {
      munmap(mapping, 4096);
      close(fd);
      return 1;
    }
    ((unsigned char *)mapping)[0] = 'Z';
    munmap(mapping, 4096);
    close(fd);
    return 0;
  }
  if (!strcmp(name, "mmap_anon_shared")) {
    void *mapping =
        mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    if (mapping == MAP_FAILED) return 1;
    ((unsigned char *)mapping)[0] = 'Z';
    munmap(mapping, 4096);
    return 0;
  }
  if (!strcmp(name, "hardlink_create")) {
    char link_path[4096];
    join_path(link_path, sizeof(link_path), root, "second-link.txt");
    unlink(link_path);
    /* Alias the existing input inode; do not create a separate writable output that
       would become a multi-link capture problem after link(2). */
    if (link(input, link_path) != 0) return 1;
    return 0;
  }
  if (!strcmp(name, "negative_lookup")) {
    char missing[4096];
    join_path(missing, sizeof(missing), root, "optional-missing.txt");
    struct stat metadata;
    if (stat(missing, &metadata) == 0) return 2;
    if (errno != ENOENT) return 3;
    return write(STDOUT_FILENO, "absent\n", 7) != 7;
  }
  if (!strcmp(name, "hardlink_input_read")) {
    char primary[4096];
    char alias[4096];
    join_path(primary, sizeof(primary), root, "input.txt");
    join_path(alias, sizeof(alias), root, "input-alias.txt");
    /* Prefer the alias when present so the recorded path is the hard-linked name. */
    const char *path = access(alias, F_OK) == 0 ? alias : primary;
    int fd = open(path, O_RDONLY);
    if (fd < 0) return 1;
    char buffer[4096];
    ssize_t count = read(fd, buffer, sizeof(buffer));
    close(fd);
    if (count < 0) return 2;
    return write(STDOUT_FILENO, buffer, (size_t)count) != count;
  }
  if (!strcmp(name, "unknown_ioctl")) {
    int pair[2], available = 0;
    if (pipe(pair) != 0) return 1;
    int result = ioctl(pair[0], FIONREAD, &available);
    close(pair[0]);
    close(pair[1]);
    return result < 0;
  }
  if (!strcmp(name, "readlink_non_symlink")) {
    char target[4096];
    errno = 0;
    ssize_t result = readlink(input, target, sizeof(target));
    return result != -1 || errno != EINVAL;
  }
  if (!strcmp(name, "tracked_file_terminal_probe")) {
    int fd = open(input, O_RDONLY);
    if (fd < 0) return 1;
    struct termios terminal;
    errno = 0;
    int result = ioctl(fd, TCGETS, &terminal);
    int saved_errno = errno;
    close(fd);
    return result != -1 || saved_errno != ENOTTY;
  }
  if (!strcmp(name, "fd_cloexec")) {
    int fd = open(input, O_RDONLY);
    if (fd < 0) return 1;
    int result = ioctl(fd, FIOCLEX);
    close(fd);
    return result != 0;
  }
  if (!strcmp(name, "at_empty_path") || !strcmp(name, "at_empty_path_observable")) {
    int fd = open(input, O_RDONLY);
    if (fd < 0) return 1;
    struct stat metadata;
    int result = syscall(SYS_newfstatat, fd, "", &metadata, AT_EMPTY_PATH);
    close(fd);
    if (result != 0) return 1;
    if (!strcmp(name, "at_empty_path_observable")) {
      // Serialize explicitly observed semantic fields, not ABI padding or stdio internals.
      uint64_t fields[] = {(uint64_t)metadata.st_size, (uint64_t)metadata.st_mode,
                           (uint64_t)metadata.st_ino, (uint64_t)metadata.st_mtim.tv_sec,
                           (uint64_t)metadata.st_mtim.tv_nsec};
      return write(STDOUT_FILENO, fields, sizeof fields) != sizeof fields;
    }
    return 0;
  }
  if (!strcmp(name, "stdout_stat_legacy") || !strcmp(name, "stdout_stat_empty")) {
    struct stat metadata;
    int result = !strcmp(name, "stdout_stat_legacy")
        ? syscall(SYS_fstat, STDOUT_FILENO, &metadata)
        : syscall(SYS_newfstatat, STDOUT_FILENO, "", &metadata, AT_EMPTY_PATH);
    if (result != 0) return 1;
    // The application observes the actual pipe inode, not just its mode.
    uint64_t fields[] = {(uint64_t)metadata.st_ino, (uint64_t)metadata.st_dev};
    return write(STDOUT_FILENO, fields, sizeof fields) != sizeof fields;
  }
  if (!strcmp(name, "at_empty_path_stale")) {
    // A named descriptor can outlive its original pathname. Use private
    // fixture paths so repeated classification runs do not mutate input.txt.
    char named[4096], moved[4096];
    join_path(named, sizeof(named), root, "stat-named.txt");
    join_path(moved, sizeof(moved), root, "stat-moved.txt");
    int writer = open(named, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (writer < 0 || write(writer, "old", 3) != 3 || close(writer) != 0) return 1;
    int fd = open(named, O_RDONLY);
    if (fd < 0 || rename(named, moved) != 0) return 2;
    writer = open(named, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (writer < 0 || write(writer, "replacement", 11) != 11 || close(writer) != 0) return 3;
    struct stat metadata;
    int result = syscall(SYS_newfstatat, fd, "", &metadata, AT_EMPTY_PATH);
    close(fd);
    return result != 0 || metadata.st_size != 3;
  }
  if (!strcmp(name, "stdin_metadata")) {
    struct stat metadata;
    return fstat(STDIN_FILENO, &metadata);
  }
  if (!strcmp(name, "proc_self")) {
    copy_file("/proc/self/status", output);
    return 0;
  }
  if (!strcmp(name, "proc_cpuinfo")) {
    copy_file("/proc/cpuinfo", output);
    return 0;
  }
  if (!strcmp(name, "hostname")) {
    struct utsname value;
    return uname(&value);
  }
  if (!strcmp(name, "uid_gid_dependency")) {
    return (getuid() == (uid_t)-1 || getgid() == (gid_t)-1);
  }
  if (!strcmp(name, "process_identity")) {
    return syscall(SYS_getpid) < 0;
  }
  if (!strcmp(name, "system_info")) {
    struct sysinfo value;
    return syscall(SYS_sysinfo, &value) < 0;
  }
  if (!strcmp(name, "cwd_dependency")) {
    char cwd[4096];
    return getcwd(cwd, sizeof(cwd)) == NULL;
  }
  if (!strcmp(name, "environment_dependency") ||
      !strcmp(name, "unset_environment_dependency")) {
    const char *value = getenv("TRACEJIT_FIXTURE_VALUE");
    if (value != NULL) {
      volatile size_t observed_length = strlen(value);
      (void)observed_length;
    }
    return 0;
  }
  if (!strcmp(name, "locale_dependency")) {
    const char *locale = getenv("LC_ALL");
    if (locale == NULL) locale = getenv("LC_CTYPE");
    if (locale == NULL) locale = getenv("LANG");
    if (locale != NULL) {
      volatile size_t observed_length = strlen(locale);
      (void)observed_length;
    }
    return 0;
  }
  if (!strcmp(name, "timezone_dependency")) {
    const char *timezone = getenv("TZ");
    if (timezone != NULL) {
      volatile size_t observed_length = strlen(timezone);
      (void)observed_length;
      return 0;
    }
    int fd = open("/etc/localtime", O_RDONLY);
    if (fd < 0) return 1;
    unsigned char byte;
    ssize_t count = read(fd, &byte, sizeof(byte));
    close(fd);
    return count != 1;
  }
  if (!strcmp(name, "tempfile_creation")) {
    unsigned char random_byte;
    if (syscall(SYS_getrandom, &random_byte, sizeof(random_byte), 0) != 1)
      return 1;
    join_path(output, sizeof(output), root, "temporary-XXXXXX");
    int fd = mkstemp(output);
    if (fd >= 0) {
      ssize_t written = write(fd, "x", 1);
      close(fd);
      unlink(output);
      if (written != 1) return 1;
    }
    return fd < 0;
  }
  if (!strcmp(name, "fork_child") || !strcmp(name, "child_file_dependency")) {
    pid_t child = fork();
    if (child == 0) {
      int fd = open(input, O_RDONLY);
      if (fd >= 0) close(fd);
      _exit(fd >= 0 ? 0 : 1);
    }
    int status;
    waitpid(child, &status, 0);
    return !WIFEXITED(status) || WEXITSTATUS(status);
  }
  if (!strcmp(name, "clone_thread")) {
    pthread_t thread;
    if (pthread_create(&thread, NULL, thread_noop, NULL) != 0) return 1;
    return pthread_join(thread, NULL) != 0;
  }
  if (!strcmp(name, "exec_child")) {
    execl("/proc/self/exe", "fixture-driver", "plain_file_read", root,
          (char *)NULL);
    return 93;
  }
  if (!strcmp(name, "interpreter_dependency")) {
    char interpreter[4096];
    join_path(interpreter, sizeof(interpreter), root, "fixture-interpreter");
    execl(interpreter, interpreter, "plain_file_read", root, (char *)NULL);
    return 94;
  }
  if (!strcmp(name, "script_dependency")) {
    char script[4096];
    join_path(script, sizeof(script), root, "fixture-script");
    execl(script, script, root, (char *)NULL);
    return 95;
  }
  if (!strcmp(name, "shared_file_write")) {
    int fd = open(output, O_WRONLY | O_CREAT | O_APPEND, 0600);
    if (fd < 0) return 1;
    ssize_t written = write(fd, "x", 1);
    close(fd);
    return written != 1;
  }
  if (!strcmp(name, "write_then_read")) {
    int fd = open(output, O_RDWR | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 1;
    if (write(fd, "x", 1) != 1 || lseek(fd, 0, SEEK_SET) != 0) {
      close(fd);
      return 1;
    }
    unsigned char byte;
    ssize_t count = read(fd, &byte, sizeof(byte));
    close(fd);
    return count != 1;
  }
  if (!strcmp(name, "rename_output")) {
    int fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 1;
    close(fd);
    return rename(output, second);
  }
  if (!strcmp(name, "create_then_readonly")) {
    /* P0-F1 Revision 3: the recorded creation succeeded on an absent name, and the program then
       made the result read-only. A repeat run's `O_WRONLY|O_CREAT|O_TRUNC` on the restored
       destination fails with EACCES, so a record whose live destination merely equals the state
       the creation produced must not be admitted. Exit 3 is the native failed-open outcome. */
    int fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return errno == EACCES ? 3 : 1;
    if (write(fd, "readonly\n", 9) != 9) {
      close(fd);
      return 1;
    }
    close(fd);
    return chmod(output, 0444) != 0;
  }
  if (!strcmp(name, "rename_input")) {
    /* P0-F1: an external source renamed into place. The source's metadata travels with the
       inode, so a source whose mode changed must not be served from the recorded output. */
    if (rename(input, second) != 0) return 1;
    return 0;
  }
  if (!strcmp(name, "rename_exchange")) {
    /* RENAME_EXCHANGE swaps two existing paths. Modeling it as delete(from)+rename(to)
       would restore the wrong Obs on a cache hit; classification must refuse. */
#ifndef RENAME_EXCHANGE
#define RENAME_EXCHANGE (1 << 1)
#endif
    int fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 1;
    if (write(fd, "AAA", 3) != 3) {
      close(fd);
      return 1;
    }
    close(fd);
    fd = open(second, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 1;
    if (write(fd, "BBB", 3) != 3) {
      close(fd);
      return 1;
    }
    close(fd);
    return syscall(SYS_renameat2, AT_FDCWD, output, AT_FDCWD, second,
                   RENAME_EXCHANGE) != 0;
  }
  if (!strcmp(name, "delete_output")) {
    int fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 1;
    close(fd);
    return unlink(output);
  }
  if (!strcmp(name, "access_check")) {
    /* Both probes steer control flow: one reports a file that must be absent, the other a file
       that must be readable. Neither writes, so only the recorded answers can invalidate it. */
    char probe[4096];
    join_path(probe, sizeof(probe), root, "probe-absent.txt");
    if (access(probe, F_OK) == 0) return 2;
    if (access(input, R_OK) != 0) return 3;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "faccessat_check")) {
    char probe[4096];
    join_path(probe, sizeof(probe), root, "probe-absent.txt");
    if (faccessat(AT_FDCWD, probe, F_OK, 0) == 0) return 2;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "pipe_roundtrip")) {
    /* One process writes one complete record into a pipe and reads it back after closing the
       write end. Every read either receives the whole request or reaches end-of-file, so the
       observed transfer does not depend on scheduling and reuse is permitted. */
    int fds[2];
    const char *payload = "tracejit\n";
    char buffer[64] = {0};
    ssize_t received;
    if (pipe(fds) != 0) return 1;
    if (write(fds[1], payload, 9) != 9) return 2;
    if (close(fds[1]) != 0) return 3;
    received = read(fds[0], buffer, sizeof(buffer));
    if (close(fds[0]) != 0) return 4;
    if (received != 9) return 5;
    if (write(STDOUT_FILENO, buffer, (size_t)received) != received) return 6;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "pipe_short_read")) {
    /* A read that is only partially satisfied while the writer still has data pending makes the
       reader's observations schedule dependent, so the classification must refuse it. The second
       pipe only orders the two events, which keeps the fixture itself deterministic: the child's
       read of 64 bytes cannot block, because one byte is already buffered. */
    int fds[2];
    int sync[2];
    pid_t child;
    char buffer[64] = {0};
    char token = 's';
    if (pipe(fds) != 0) return 1;
    if (pipe(sync) != 0) return 2;
    child = fork();
    if (child < 0) return 3;
    if (child == 0) {
      if (close(fds[1]) != 0) _exit(4);
      if (close(sync[0]) != 0) _exit(5);
      if (read(fds[0], buffer, sizeof(buffer)) != 1) _exit(6);
      if (write(sync[1], &token, 1) != 1) _exit(7);
      _exit(0);
    }
    if (close(fds[0]) != 0) return 8;
    if (close(sync[1]) != 0) return 9;
    if (write(fds[1], "a", 1) != 1) return 10;
    if (read(sync[0], &token, 1) != 1) return 11;
    if (write(fds[1], "b", 1) != 1) return 12;
    if (close(fds[1]) != 0) return 13;
    if (waitpid(child, NULL, 0) != child) return 14;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "dev_null_open_write")) {
    /* The null device discards every write and never reports content, so a descriptor opened on
       it carries no observable. Its identity is the device node, not the pathname. */
    int fd = open("/dev/null", O_WRONLY);
    if (fd < 0) return 1;
    if (write(fd, "discarded\n", 10) != 10) return 2;
    struct stat metadata;
    if (fstat(fd, &metadata) != 0) return 3;
    if (close(fd) != 0) return 4;
    int read_fd = open("/dev/null", O_RDONLY);
    if (read_fd < 0) return 5;
    char byte;
    if (read(read_fd, &byte, 1) != 0) return 6;
    if (close(read_fd) != 0) return 7;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "epoll_create_close")) {
    /* An epoll instance that is only created and closed holds no state any caller can observe. */
    int first = epoll_create1(EPOLL_CLOEXEC);
    if (first < 0) return 1;
    int second = epoll_create1(0);
    if (second < 0) return 2;
    if (dup2(first, first) != first) return 3;
    if (close(first) != 0) return 4;
    if (close(second) != 0) return 5;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "epoll_ctl_use")) {
    /* Registering a descriptor makes readiness observable, so this must stay refused. */
    int fds[2];
    if (pipe(fds) != 0) return 1;
    int instance = epoll_create1(EPOLL_CLOEXEC);
    if (instance < 0) return 2;
    struct epoll_event event = {.events = EPOLLIN, .data = {.fd = fds[0]}};
    if (epoll_ctl(instance, EPOLL_CTL_ADD, fds[0], &event) != 0) return 3;
    if (close(instance) != 0) return 4;
    if (close(fds[0]) != 0 || close(fds[1]) != 0) return 5;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "regular_file_setfl_nonblock")) {
    /* O_NONBLOCK has no effect on regular-file I/O, and the descriptor is private to this
       process, so the rewrite is unobservable. */
    int fd = open(input, O_RDONLY);
    if (fd < 0) return 1;
    int flags = fcntl(fd, F_GETFL);
    if (flags < 0) return 2;
    if (fcntl(fd, F_SETFL, flags | O_NONBLOCK) != 0) return 3;
    char buffer[16];
    ssize_t count = read(fd, buffer, sizeof(buffer));
    if (count <= 0) return 4;
    if (fcntl(fd, F_SETFL, flags) != 0) return 5;
    if (close(fd) != 0) return 6;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "regular_file_fionbio")) {
    int fd = open(input, O_RDONLY);
    if (fd < 0) return 1;
    int enabled = 1;
    if (ioctl(fd, FIONBIO, &enabled) != 0) return 2;
    char buffer[16];
    if (read(fd, buffer, sizeof(buffer)) <= 0) return 3;
    if (close(fd) != 0) return 4;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "pipe_setfl_nonblock")) {
    /* A pipe end shares its description with the other end and turns a would-block write into
       EAGAIN, which a native rerun can observe differently. Must stay refused. */
    int fds[2];
    if (pipe(fds) != 0) return 1;
    int flags = fcntl(fds[0], F_GETFL);
    if (flags < 0) return 2;
    if (fcntl(fds[0], F_SETFL, flags | O_NONBLOCK) != 0) return 3;
    if (write(fds[1], "x", 1) != 1) return 4;
    char byte;
    if (read(fds[0], &byte, 1) != 1) return 5;
    if (close(fds[0]) != 0 || close(fds[1]) != 0) return 6;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "regular_file_setfl_append")) {
    /* O_APPEND changes where the next write lands, so the rewrite is observable and refused. */
    int fd = open(input, O_RDWR);
    if (fd < 0) return 1;
    int flags = fcntl(fd, F_GETFL);
    if (flags < 0) return 2;
    if (fcntl(fd, F_SETFL, flags | O_APPEND) != 0) return 3;
    if (close(fd) != 0) return 4;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "nonzero_exit")) return 7;
  if (!strcmp(name, "stdout_only"))
    return write(STDOUT_FILENO, "stdout fixture\n", 15) != 15;
  if (!strcmp(name, "stderr_only"))
    return write(STDERR_FILENO, "stderr fixture\n", 15) != 15;
  if (!strcmp(name, "dup2_same_file")) {
    int fd = open(input, O_RDONLY);
    if (fd < 0) return 1;
    int flags = fcntl(fd, F_GETFD);
    if (flags < 0 || fcntl(fd, F_SETFD, flags | FD_CLOEXEC) != 0) return 2;
    if (dup2(fd, fd) != fd) return 3;
    if ((fcntl(fd, F_GETFD) & FD_CLOEXEC) == 0) return 4;
    char byte;
    if (read(fd, &byte, 1) != 1) return 5;
    close(fd);
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "dup2_same_pipe")) {
    int fds[2];
    char buffer[16] = {0};
    if (pipe(fds) != 0) return 1;
    if (write(fds[1], "tracejit\n", 9) != 9) return 2;
    if (close(fds[1]) != 0) return 3;
    if (dup2(fds[0], fds[0]) != fds[0]) return 4;
    if (read(fds[0], buffer, sizeof(buffer)) != 9) return 5;
    if (close(fds[0]) != 0) return 6;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "dup2_same_directory")) {
    char directory[4096];
    char first[4096] = {0};
    char second[4096] = {0};
    join_path(directory, sizeof(directory), root, "enumdir");
    int fd = open(directory, O_RDONLY | O_DIRECTORY);
    if (fd < 0) return 1;
    if (syscall(SYS_getdents64, fd, first, sizeof(first)) < 0) return 2;
    if (dup2(fd, fd) != fd) return 3;
    if (syscall(SYS_getdents64, fd, second, sizeof(second)) < 0) return 4;
    if (close(fd) != 0) return 5;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "inherited_fd9_read")) {
    char buffer[8];
    ssize_t count = read(9, buffer, sizeof(buffer));
    if (count < 0) {
      if (write(STDOUT_FILENO, "ERR\n", 4) != 4) return 4;
      return 3;
    }
    if (count == 0) return write(STDOUT_FILENO, "EOF\n", 4) != 4;
    return write(STDOUT_FILENO, "DATA\n", 5) != 5;
  }
  if (!strcmp(name, "dev_null_read") || !strcmp(name, "dev_null_reads") ||
      !strcmp(name, "dev_null_alias_read")) {
    char buffer[8];
    struct iovec vector = {.iov_base = buffer, .iov_len = sizeof(buffer)};
    int fd = STDIN_FILENO;
    if (!strcmp(name, "dev_null_alias_read")) {
      if (dup2(STDIN_FILENO, 9) != 9) return 1;
      fd = 9;
    }
    if (read(fd, buffer, sizeof(buffer)) != 0) return 2;
    if (!strcmp(name, "dev_null_reads") &&
        (pread(fd, buffer, sizeof(buffer), 0) != 0 ||
         readv(fd, &vector, 1) != 0))
      return 3;
    if (fd == 9 && close(fd) != 0) return 4;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "stdin_report")) {
    char buffer[8];
    ssize_t count = read(STDIN_FILENO, buffer, sizeof(buffer));
    if (count < 0) return 2;
    if (count == 0) return write(STDOUT_FILENO, "EOF\n", 4) != 4;
    return write(STDOUT_FILENO, "DATA\n", 5) != 5;
  }
  if (!strcmp(name, "inherited_read_probe")) {
    char buffer[8];
    if (read(STDIN_FILENO, buffer, sizeof(buffer)) < 0) return 1;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "dev_null_lseek")) {
    if (lseek(STDIN_FILENO, 0, SEEK_CUR) != 0) return 1;
    if (lseek(STDIN_FILENO, 7, SEEK_SET) != 0) return 2;
    if (lseek(STDIN_FILENO, 0, SEEK_END) != 0) return 3;
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "inherited_seek_probe")) {
    lseek(STDIN_FILENO, 0, SEEK_CUR);
    lseek(STDIN_FILENO, 7, SEEK_SET);
    lseek(STDIN_FILENO, 0, SEEK_END);
    copy_file(input, output);
    return 0;
  }
  if (!strcmp(name, "output_presence_stdout") ||
      !strcmp(name, "output_presence_stderr")) {
    /* The output's pre-state steers the bytes this program writes. A cache hit with a
       different pre-state is therefore a false hit, and a corrupted stream must be rejected
       before the recorded output is restored. */
    struct stat metadata;
    int present = stat(output, &metadata) == 0;
    int fd = open(output, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 1;
    const char *payload = present ? "PRESENT\n" : "ABSENT\n";
    size_t length = strlen(payload);
    if (write(fd, payload, length) != (ssize_t)length) {
      close(fd);
      return 2;
    }
    close(fd);
    if (!strcmp(name, "output_presence_stdout"))
      return write(STDOUT_FILENO, "stream fixture\n", 15) != 15;
    return write(STDERR_FILENO, "stream fixture\n", 15) != 15;
  }
  if (!strcmp(name, "file_mtime_changed")) {
    struct stat metadata;
    return stat(input, &metadata);
  }
  if (!strcmp(name, "symlink_target_changed")) {
    join_path(input, sizeof(input), root, "input-link");
  }
  if (!strcmp(name, "read_to_stdout")) {
    int fd = open(input, O_RDONLY);
    if (fd < 0) return 91;
    char buffer[4096];
    ssize_t count = read(fd, buffer, sizeof(buffer));
    close(fd);
    if (count < 0) return 92;
    return write(STDOUT_FILENO, buffer, (size_t)count) != count;
  }
  copy_file(input, output);
  return 0;
}
