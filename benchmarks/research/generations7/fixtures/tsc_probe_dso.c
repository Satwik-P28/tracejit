/* Shared-library half of the PR_SET_TSC probe: does the trap apply to code that was not in the
 * main executable when the setting was made? */
#include <signal.h>
#include <setjmp.h>

static sigjmp_buf jump;

static void on_segv(int signal) {
    (void)signal;
    siglongjmp(jump, 1);
}

int run_rdtsc(void) {
    struct sigaction action;
    action.sa_handler = on_segv;
    action.sa_flags = 0;
    sigemptyset(&action.sa_mask);
    sigaction(SIGSEGV, &action, 0);
    if (sigsetjmp(jump, 1) == 0) {
        unsigned int low, high;
        __asm__ volatile("rdtsc" : "=a"(low), "=d"(high));
        (void)low;
        (void)high;
        return 0;
    }
    return 1;
}
