/* TJ-RESTORE-001 workload: one file in, one 16 MiB file out.
 *
 * Allocation-free and clock-free on purpose. On this glibc the malloc path probes
 * `getrandom`, which makes a program `Nondeterministic` and therefore never reusable, so a
 * stack/BSS buffer and plain `open`/`read`/`write`/`close` are what keep the session in the
 * `Guarded` class that TJ-EXP-002 measured. Nothing here depends on the environment.
 */
#include <fcntl.h>
#include <unistd.h>

#define TJ_BLOCKS 256
#define TJ_BUFFER 65536

static char buffer[TJ_BUFFER];

int main(int argc, char **argv) {
  if (argc != 3) {
    return 2;
  }
  int source = open(argv[1], O_RDONLY);
  if (source < 0) {
    return 3;
  }
  ssize_t filled = 0;
  while (filled < TJ_BUFFER) {
    ssize_t read_once = read(source, buffer + filled, (size_t)(TJ_BUFFER - filled));
    if (read_once < 0) {
      return 4;
    }
    if (read_once == 0) {
      break;
    }
    filled += read_once;
  }
  if (close(source) != 0) {
    return 5;
  }
  if (filled != TJ_BUFFER) {
    return 6;
  }
  int output = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0644);
  if (output < 0) {
    return 7;
  }
  for (int block = 0; block < TJ_BLOCKS; block++) {
    ssize_t written = 0;
    while (written < TJ_BUFFER) {
      ssize_t wrote = write(output, buffer + written, (size_t)(TJ_BUFFER - written));
      if (wrote <= 0) {
        return 8;
      }
      written += wrote;
    }
  }
  if (close(output) != 0) {
    return 9;
  }
  return 0;
}
