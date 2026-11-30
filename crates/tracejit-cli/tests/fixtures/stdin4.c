/* Read at most four bytes from stdin and write them back.
 *
 * No stdio and no allocation: glibc seeds tcache with getrandom on the first allocation, which
 * would make the process nondeterministic for a reason unrelated to the descriptor under test. */
#include <unistd.h>

int main(void) {
    char buffer[4];
    ssize_t count = read(0, buffer, sizeof buffer);
    if (count > 0) {
        if (write(1, buffer, (size_t)count) < 0) return 1;
    }
    return 0;
}
