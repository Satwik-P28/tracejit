/* Adversarial probe for the failed-open contract.
 *
 * Attempts open(argv[1], O_CREAT|O_WRONLY, 0600) and prints exactly the observable the
 * contract has to reproduce: the errno on failure. Allocation-free on purpose so a native
 * classification is possible (glibc's malloc tcache probe calls getrandom).
 *
 * argv[2] optionally selects flags: "rdonly-created" opens O_RDONLY|O_CREAT, "append"
 * opens O_WRONLY|O_CREAT|O_APPEND.
 */
#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <unistd.h>

static void emit(const char *tag, long value) {
  char buf[96];
  int n = 0;
  while (*tag) buf[n++] = *tag++;
  buf[n++] = ' ';
  if (value < 0) {
    buf[n++] = '-';
    value = -value;
  }
  char digits[24];
  int d = 0;
  if (value == 0) digits[d++] = '0';
  while (value > 0) {
    digits[d++] = (char)('0' + (value % 10));
    value /= 10;
  }
  while (d > 0) buf[n++] = digits[--d];
  buf[n++] = '\n';
  write(1, buf, (size_t)n);
}

int main(int argc, char **argv) {
  if (argc < 2) return 2;
  int flags = O_CREAT | O_WRONLY;
  if (argc > 2) {
    if (strcmp(argv[2], "rdonly-created") == 0) flags = O_CREAT | O_RDONLY;
    else if (strcmp(argv[2], "append") == 0) flags = O_CREAT | O_WRONLY | O_APPEND;
    else if (strcmp(argv[2], "excl") == 0) flags = O_CREAT | O_WRONLY | O_EXCL;
    else if (strcmp(argv[2], "trunc") == 0) flags = O_WRONLY | O_TRUNC;
    else if (strcmp(argv[2], "rdonly") == 0) flags = O_RDONLY;
    else if (strcmp(argv[2], "nofollow") == 0) flags = O_CREAT | O_WRONLY | O_NOFOLLOW;
  }
  int fd = open(argv[1], flags, 0600);
  if (fd >= 0) {
    emit("ok fd", fd);
    close(fd);
    return 0;
  }
  emit("errno", errno);
  return 1;
}
