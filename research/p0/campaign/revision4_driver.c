/*
 * P0-F1 Revision 4 campaign driver.
 *
 * Two operations, each deterministic given its pre-state, each writing only through the syscalls
 * the tracer models. Kept separate from `p0_driver.c` so the Revision 2/3 raw records keep the
 * driver hash they were produced with.
 *
 * `replace_out` is the compiler pattern: remove the destination, then create it again. On ext4 the
 * freed inode number is handed to the new file, which is the identity the Revision 4 lifetime table
 * must treat as retired rather than inherit.
 *
 * `modify_out` is an existing-file write, so its record is only reusable while the destination is
 * an existing writable regular file: that is the pre-state class a restore must replace through a
 * backup, which is what the prepublication differential needs.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <unistd.h>

static int write_all(int descriptor, const char *data, size_t length) {
  size_t offset = 0;
  while (offset < length) {
    ssize_t written = write(descriptor, data + offset, length - offset);
    if (written <= 0) return -1;
    offset += (size_t)written;
  }
  return 0;
}

int main(int argc, char **argv) {
  if (argc < 2) return 64;
  if (!strcmp(argv[1], "replace_out")) {
    if (argc != 4) return 64;
    if (unlink(argv[2]) != 0 && errno != ENOENT) return 65;
    int descriptor = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (descriptor < 0) return 66;
    int written = write_all(descriptor, argv[3], strlen(argv[3]));
    int saved = written == 0 ? 0 : errno;
    if (close(descriptor) != 0) return 67;
    if (written != 0) return saved == 0 ? 68 : 69;
    return 0;
  }
  if (!strcmp(argv[1], "modify_out")) {
    if (argc != 4) return 64;
    int descriptor = open(argv[2], O_WRONLY | O_TRUNC);
    if (descriptor < 0) return 70;
    int written = write_all(descriptor, argv[3], strlen(argv[3]));
    if (close(descriptor) != 0) return 71;
    return written == 0 ? 0 : 72;
  }
  return 64;
}
