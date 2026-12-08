/*
 * P0 observation-completeness campaign driver.
 *
 * One operation per invocation. Every operation is deterministic given its pre-state, writes
 * only with write(2)/read(2)/stat-family calls that the tracer models, and never inspects its own
 * stdout (a descriptor fstat on the capture pipe is an unmodelled effect and would turn every
 * case into a refusal).
 *
 * The driver deliberately does not print inode or device numbers: they differ between the cached
 * workspace and an oracle rebuild, and they are not part of the contract's observation.
 *
 * Exit status is 0 unless an operation reports a failure the case means to observe; failures are
 * printed, not signalled, so stdout/stderr/exit are all part of the observable.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/auxv.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#include <x86intrin.h>

static int emit(const char *data, size_t length) {
  size_t offset = 0;
  while (offset < length) {
    ssize_t written = write(STDOUT_FILENO, data + offset, length - offset);
    if (written <= 0) return 1;
    offset += (size_t)written;
  }
  return 0;
}

static int emits(const char *text) { return emit(text, strlen(text)); }

static int emitf(const char *format, ...) {
  char buffer[512];
  va_list arguments;
  va_start(arguments, format);
  int length = vsnprintf(buffer, sizeof(buffer), format, arguments);
  va_end(arguments);
  if (length < 0 || (size_t)length >= sizeof(buffer)) return 1;
  return emit(buffer, (size_t)length);
}

/* Streams a whole regular file to stdout. Returns 0, or 1 after printing the errno. */
static int stream_file(const char *path) {
  char buffer[4096];
  int descriptor = open(path, O_RDONLY);
  if (descriptor < 0) return emitf("open-errno=%d\n", errno);
  for (;;) {
    ssize_t count = read(descriptor, buffer, sizeof(buffer));
    if (count == 0) break;
    if (count < 0) {
      int saved = errno;
      close(descriptor);
      return emitf("read-errno=%d\n", saved);
    }
    if (emit(buffer, (size_t)count) != 0) {
      close(descriptor);
      return 1;
    }
  }
  if (close(descriptor) != 0) return emitf("close-errno=%d\n", errno);
  return 0;
}

static int write_all(int descriptor, const char *data, size_t length) {
  size_t offset = 0;
  while (offset < length) {
    ssize_t written = write(descriptor, data + offset, length - offset);
    if (written <= 0) return -1;
    offset += (size_t)written;
  }
  return 0;
}

static int compare_names(const void *left, const void *right) {
  return strcmp(*(const char *const *)left, *(const char *const *)right);
}

int main(int argc, char **argv) {
  if (argc < 2) return 64;
  const char *operation = argv[1];

  if (!strcmp(operation, "read_print")) {
    if (argc != 3) return 64;
    return stream_file(argv[2]);
  }
  if (!strcmp(operation, "read_two")) {
    if (argc != 4) return 64;
    if (stream_file(argv[2]) != 0) return 1;
    return stream_file(argv[3]);
  }
  if (!strcmp(operation, "copy_in")) {
    if (argc != 4) return 64;
    char buffer[4096];
    int source = open(argv[2], O_RDONLY);
    if (source < 0) return emitf("open-errno=%d\n", errno);
    int destination = open(argv[3], O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (destination < 0) {
      close(source);
      return emitf("create-errno=%d\n", errno);
    }
    for (;;) {
      ssize_t count = read(source, buffer, sizeof(buffer));
      if (count == 0) break;
      if (count < 0 || write_all(destination, buffer, (size_t)count) != 0) {
        int saved = errno;
        close(source);
        close(destination);
        return emitf("copy-errno=%d\n", saved);
      }
    }
    close(source);
    if (close(destination) != 0) return emitf("close-errno=%d\n", errno);
    return 0;
  }
  // P0-F1 Revision 3: the recorded creation succeeded on an absent name and the program then made
  // the result read-only. A repeat `O_WRONLY|O_CREAT|O_TRUNC` on the restored destination fails
  // with EACCES, so admitting the record because the live metadata equals the produced metadata
  // would serve an output the program could not have produced.
  if (!strcmp(operation, "create_readonly")) {
    if (argc != 4) return 64;
    int descriptor = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (descriptor < 0) return emitf("create-errno=%d\n", errno);
    if (write_all(descriptor, argv[3], strlen(argv[3])) != 0) {
      int saved = errno;
      close(descriptor);
      return emitf("write-errno=%d\n", saved);
    }
    if (close(descriptor) != 0) return emitf("close-errno=%d\n", errno);
    if (chmod(argv[2], 0444) != 0) return emitf("chmod-errno=%d\n", errno);
    return 0;
  }
  // P0-F1 Revision 3: the created output carries a set-user-ID bit. An unprivileged truncation
  // clears it, so the equivalence between the recorded creation and a repeat run on the produced
  // destination is not established and the obligation refuses.
  if (!strcmp(operation, "create_setuid")) {
    if (argc != 4) return 64;
    int descriptor = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (descriptor < 0) return emitf("create-errno=%d\n", errno);
    if (write_all(descriptor, argv[3], strlen(argv[3])) != 0) {
      int saved = errno;
      close(descriptor);
      return emitf("write-errno=%d\n", saved);
    }
    if (close(descriptor) != 0) return emitf("close-errno=%d\n", errno);
    if (chmod(argv[2], 04644) != 0) return emitf("chmod-errno=%d\n", errno);
    return 0;
  }
  // P0-F1: the umask return value is an ordinary process observation, even with no file
  // creation. The argument and the returned previous mask are both normalized to 0777.
  if (!strcmp(operation, "umask_return")) {
    mode_t previous = umask(0022);
    return emitf("%03o\n", (unsigned)previous);
  }
  // P0-F1: bits above 0777 in the argument are discarded by the kernel, not rejected.
  if (!strcmp(operation, "umask_bits")) {
    if (argc != 5) return 64;
    unsigned argument = (unsigned)strtoul(argv[2], NULL, 8);
    mode_t previous = umask((mode_t)argument);
    int descriptor = open(argv[3], O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (descriptor < 0) return emitf("create-errno=%d\n", errno);
    if (write_all(descriptor, argv[4], strlen(argv[4])) != 0) {
      int saved = errno;
      close(descriptor);
      return emitf("write-errno=%d\n", saved);
    }
    if (close(descriptor) != 0) return emitf("close-errno=%d\n", errno);
    return emitf("previous=%03o\n", (unsigned)previous);
  }
  if (!strcmp(operation, "create_out")) {
    if (argc != 4) return 64;
    int descriptor = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (descriptor < 0) return emitf("create-errno=%d\n", errno);
    if (write_all(descriptor, argv[3], strlen(argv[3])) != 0) {
      int saved = errno;
      close(descriptor);
      return emitf("write-errno=%d\n", saved);
    }
    if (close(descriptor) != 0) return emitf("close-errno=%d\n", errno);
    return 0;
  }
  if (!strcmp(operation, "mkdir_out")) {
    if (argc != 3) return 64;
    if (mkdir(argv[2], 0777) != 0) return emitf("mkdir-errno=%d\n", errno);
    return emits("mkdir-ok\n");
  }
  if (!strcmp(operation, "mkdir_existing")) {
    if (argc != 3) return 64;
    if (mkdir(argv[2], 0777) != 0) return emitf("mkdir-errno=%d\n", errno);
    return emits("mkdir-ok\n");
  }
  if (!strcmp(operation, "append_out")) {
    if (argc != 4) return 64;
    int descriptor = open(argv[2], O_WRONLY | O_CREAT | O_APPEND, 0666);
    if (descriptor < 0) return emitf("append-errno=%d\n", errno);
    if (write_all(descriptor, argv[3], strlen(argv[3])) != 0) {
      int saved = errno;
      close(descriptor);
      return emitf("write-errno=%d\n", saved);
    }
    if (close(descriptor) != 0) return emitf("close-errno=%d\n", errno);
    return 0;
  }
  if (!strcmp(operation, "write_then_read")) {
    if (argc != 4) return 64;
    char buffer[128];
    int descriptor = open(argv[2], O_RDWR | O_CREAT | O_TRUNC, 0666);
    if (descriptor < 0) return emitf("create-errno=%d\n", errno);
    if (write_all(descriptor, argv[3], strlen(argv[3])) != 0) {
      int saved = errno;
      close(descriptor);
      return emitf("write-errno=%d\n", saved);
    }
    if (lseek(descriptor, 0, SEEK_SET) != 0) {
      close(descriptor);
      return emits("seek-errno\n");
    }
    ssize_t count = read(descriptor, buffer, sizeof(buffer));
    close(descriptor);
    if (count < 0) return emitf("read-errno=%d\n", errno);
    return emit(buffer, (size_t)count);
  }
  if (!strcmp(operation, "truncate_path")) {
    if (argc != 3) return 64;
    if (truncate(argv[2], 0) != 0) return emitf("truncate-errno=%d\n", errno);
    return emits("truncate-ok\n");
  }
  if (!strcmp(operation, "delete_then_create")) {
    if (argc != 4) return 64;
    if (unlink(argv[2]) != 0 && errno != ENOENT) return emitf("unlink-errno=%d\n", errno);
    int descriptor = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (descriptor < 0) return emitf("create-errno=%d\n", errno);
    if (write_all(descriptor, argv[3], strlen(argv[3])) != 0) {
      int saved = errno;
      close(descriptor);
      return emitf("write-errno=%d\n", saved);
    }
    if (close(descriptor) != 0) return emitf("close-errno=%d\n", errno);
    return 0;
  }
  if (!strcmp(operation, "unlink_path")) {
    if (argc != 3) return 64;
    if (unlink(argv[2]) != 0) return emitf("unlink-errno=%d\n", errno);
    return emits("unlink-ok\n");
  }
  if (!strcmp(operation, "rename_move")) {
    if (argc != 4) return 64;
    if (rename(argv[2], argv[3]) != 0) return emitf("rename-errno=%d\n", errno);
    return emits("rename-ok\n");
  }
  if (!strcmp(operation, "stat_print")) {
    if (argc != 3) return 64;
    struct stat metadata;
    if (stat(argv[2], &metadata) != 0) return emitf("stat-errno=%d\n", errno);
    return emitf("mode=%o,size=%lld,nlink=%lu,mtime=%lld\n", (unsigned)metadata.st_mode,
                 (long long)metadata.st_size, (unsigned long)metadata.st_nlink,
                 (long long)metadata.st_mtime);
  }
  if (!strcmp(operation, "mode_gate")) {
    if (argc != 5) return 64;
    struct stat metadata;
    if (stat(argv[2], &metadata) != 0) return emitf("stat-errno=%d\n", errno);
    return emits((metadata.st_mode & 0111) ? argv[4] : argv[3]);
  }
  if (!strcmp(operation, "size_gate")) {
    if (argc != 6) return 64;
    struct stat metadata;
    if (stat(argv[2], &metadata) != 0) return emitf("stat-errno=%d\n", errno);
    long threshold = strtol(argv[3], NULL, 10);
    return emits(((long long)metadata.st_size >= threshold) ? argv[5] : argv[4]);
  }
  if (!strcmp(operation, "neg_lookup")) {
    if (argc != 3) return 64;
    struct stat metadata;
    if (lstat(argv[2], &metadata) != 0) return emits("absent\n");
    if (S_ISLNK(metadata.st_mode)) return emits("present-symlink\n");
    if (!S_ISREG(metadata.st_mode)) return emits("present-other\n");
    emits("present:");
    return stream_file(argv[2]);
  }
  if (!strcmp(operation, "readlink_print")) {
    if (argc != 3) return 64;
    char buffer[512];
    ssize_t count = readlink(argv[2], buffer, sizeof(buffer));
    if (count < 0) return emitf("readlink-errno=%d\n", errno);
    return emit(buffer, (size_t)count) == 0 ? emits("\n") : 1;
  }
  if (!strcmp(operation, "readdir_print")) {
    if (argc != 3) return 64;
    DIR *directory = opendir(argv[2]);
    if (!directory) return emitf("opendir-errno=%d\n", errno);
    const char *names[256];
    size_t count = 0;
    struct dirent *entry;
    while ((entry = readdir(directory)) != NULL && count < 256) {
      if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..")) continue;
      names[count++] = strdup(entry->d_name);
    }
    closedir(directory);
    qsort(names, count, sizeof(names[0]), compare_names);
    for (size_t index = 0; index < count; index++) {
      if (index > 0 && emits(",") != 0) return 1;
      if (emits(names[index]) != 0) return 1;
      free((void *)names[index]);
    }
    return emits("\n");
  }
  if (!strcmp(operation, "fd_stat_print")) {
    if (argc != 3) return 64;
    int descriptor = open(argv[2], O_RDONLY);
    if (descriptor < 0) return emitf("open-errno=%d\n", errno);
    struct stat metadata;
    if (fstat(descriptor, &metadata) != 0) {
      int saved = errno;
      close(descriptor);
      return emitf("fstat-errno=%d\n", saved);
    }
    close(descriptor);
    return emitf("mode=%o,size=%lld,nlink=%lu\n", (unsigned)metadata.st_mode,
                 (long long)metadata.st_size, (unsigned long)metadata.st_nlink);
  }
  if (!strcmp(operation, "hardlink_make")) {
    if (argc != 4) return 64;
    if (link(argv[2], argv[3]) != 0) return emitf("link-errno=%d\n", errno);
    return emits("link-ok\n");
  }
  if (!strcmp(operation, "symlink_make")) {
    if (argc != 4) return 64;
    if (symlink(argv[2], argv[3]) != 0) return emitf("symlink-errno=%d\n", errno);
    return emits("symlink-ok\n");
  }
  if (!strcmp(operation, "access_print")) {
    if (argc != 3) return 64;
    if (access(argv[2], R_OK) != 0) return emitf("denied=%d\n", errno);
    return emits("allowed\n");
  }
  if (!strcmp(operation, "errno_print")) {
    if (argc != 3) return 64;
    int descriptor = open(argv[2], O_RDONLY);
    if (descriptor < 0) return emitf("open-errno=%d\n", errno);
    close(descriptor);
    return emits("opened\n");
  }
  if (!strcmp(operation, "getenv_print")) {
    if (argc != 3) return 64;
    const char *value = getenv(argv[2]);
    if (!value) return emits("unset\n");
    return emitf("value=%s\n", value);
  }
  if (!strcmp(operation, "cwd_print")) {
    char buffer[1024];
    if (!getcwd(buffer, sizeof(buffer))) return emitf("getcwd-errno=%d\n", errno);
    return emitf("%s\n", buffer);
  }
  if (!strcmp(operation, "rdtsc_print")) {
    unsigned long long counter = __rdtsc();
    return emitf("%llu\n", counter & 0xffffffffULL);
  }
  if (!strcmp(operation, "auxv_random_print")) {
    const unsigned char *random = (const unsigned char *)getauxval(AT_RANDOM);
    if (!random) return emits("no-auxv\n");
    char buffer[32];
    for (int index = 0; index < 8; index++)
      snprintf(buffer + index * 2, 3, "%02x", random[index]);
    buffer[16] = '\n';
    buffer[17] = '\0';
    return emits(buffer);
  }
  if (!strcmp(operation, "read_stdin_print")) {
    char buffer[4096];
    for (;;) {
      ssize_t count = read(STDIN_FILENO, buffer, sizeof(buffer));
      if (count == 0) return 0;
      if (count < 0) return emitf("stdin-errno=%d\n", errno);
      if (emit(buffer, (size_t)count) != 0) return 1;
    }
  }
  return 63;
}
