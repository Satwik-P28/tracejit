/* Hidden-channel probes: observations that need no intercepted syscall.
 * Each prints an observable that differs between two native executions. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/auxv.h>
#include <unistd.h>
#if defined(__x86_64__)
#include <x86intrin.h>
#endif

int main(int argc, char **argv) {
  char buf[64];
  int n = 0;
  const char *what = argc > 1 ? argv[1] : "rdtsc";
  if (strcmp(what, "rdtsc") == 0) {
#if defined(__x86_64__)
    unsigned long long t = __rdtsc();
    n = snprintf(buf, sizeof buf, "tsc %llu\n", t & 0xffffULL);
#else
    n = snprintf(buf, sizeof buf, "no-tsc\n");
#endif
  } else if (strcmp(what, "auxv") == 0) {
    unsigned char *r = (unsigned char *)getauxval(AT_RANDOM);
    n = snprintf(buf, sizeof buf, "rand %02x%02x%02x%02x\n", r[0], r[1], r[2], r[3]);
  } else if (strcmp(what, "getcpu") == 0) {
    int cpu = (int)sched_getcpu();
    n = snprintf(buf, sizeof buf, "cpu %d\n", cpu);
  } else if (strcmp(what, "addr") == 0) {
    n = snprintf(buf, sizeof buf, "addr %lx\n", (unsigned long)(void *)main);
  }
  write(1, buf, (size_t)n);
  return 0;
}
