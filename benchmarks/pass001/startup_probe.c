/* Tick-quantized process startup, exactly as `tracejit_core::process_startup_ns` derives it.
 *
 * `process_startup_ns` reads field 22 (starttime) of `/proc/self/stat`, converts clock ticks
 * to nanoseconds with `sysconf(_SC_CLK_TCK)`, and subtracts that from `CLOCK_BOOTTIME`. Field
 * 22 is quantized to one tick, so the result is `true + uniform[0, 1 tick)` — on a 100 Hz
 * host an upper bound with up to 10 ms of error, not a measurement.
 *
 * This program prints both the tick-based estimate and nothing else, so a harness can compare
 * it against the wall clock of the whole process (fork+exec+run) on the same host:
 *
 *   cc -O0 -o startup_probe startup_probe.c
 *   python3 - <<'PY'
 *   import subprocess, statistics, time
 *   reported, wall = [], []
 *   for _ in range(20):
 *       t = time.perf_counter()
 *       out = subprocess.run(["./startup_probe"], capture_output=True, text=True).stdout
 *       wall.append((time.perf_counter() - t) * 1e9)
 *       reported.append(int(out))
 *   print(statistics.median(reported) / 1e6, statistics.median(wall) / 1e6)
 *   PY
 *
 * Build: cc -O0 -Wall -Wextra -o startup_probe benchmarks/pass001/startup_probe.c
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

/* Field 22 of /proc/<pid>/stat: clock ticks after boot when the process started. The command
 * name in field 2 may itself contain spaces and parentheses, so fields are counted from the
 * last ')'. */
static unsigned long long start_ticks(const char *stat) {
    const char *close = strrchr(stat, ')');
    if (close == NULL) {
        return 0;
    }
    const char *cursor = close + 1;
    unsigned long long fields[32];
    size_t count = 0;
    while (*cursor != '\0' && count < 32) {
        while (*cursor == ' ') {
            cursor++;
        }
        if (*cursor == '\0') {
            break;
        }
        char *end = NULL;
        fields[count] = strtoull(cursor, &end, 10);
        count++;
        /* A non-numeric field (the state character in field 3) does not advance strtoull. */
        cursor = (end == cursor) ? cursor + 1 : end;
    }
    return count > 19 ? fields[19] : 0;
}

int main(void) {
    char buffer[4096];
    FILE *stat = fopen("/proc/self/stat", "r");
    if (stat == NULL) {
        return 1;
    }
    if (fgets(buffer, sizeof buffer, stat) == NULL) {
        fclose(stat);
        return 1;
    }
    fclose(stat);

    unsigned long long ticks = start_ticks(buffer);
    long hz = sysconf(_SC_CLK_TCK);
    if (hz <= 0) {
        return 1;
    }
    struct timespec now;
    if (clock_gettime(CLOCK_BOOTTIME, &now) != 0) {
        return 1;
    }
    unsigned long long nanoseconds =
        (unsigned long long)now.tv_sec * 1000000000ULL + (unsigned long long)now.tv_nsec;
    unsigned long long start = ticks * 1000000000ULL / (unsigned long long)hz;
    printf("%llu\n", nanoseconds - start);
    return 0;
}
