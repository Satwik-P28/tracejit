/* Phase 7 capability probe: can an unprivileged process trap the timestamp counter?
 *
 * PR_SET_TSC with PR_TSC_SIGSEGV makes RDTSC/RDTSCP raise SIGSEGV instead of returning the
 * counter. This probe answers the questions a contract needs answered before it can claim
 * anything about instruction-level nondeterminism:
 *
 *   - does the prctl succeed without privileges,
 *   - does the fault actually arrive,
 *   - is the setting preserved across fork, exec, threads and shared-library calls,
 *   - can it be restored.
 *
 * Detection only. Nothing here emulates the instruction, and no value is invented: the probe
 * reports whether a fault is observable, which is the precondition for *refusing* to claim
 * transparent reuse. A trapped instruction in a real workload kills the process; that is why
 * this is a research probe and not a product mode.
 *
 * Build:
 *   gcc -O2 -o tsc_probe tsc_probe.c -ldl -pthread
 *   gcc -O2 -shared -fPIC -o libtsc_probe.so tsc_probe_dso.c
 *   gcc -O2 -static -o tsc_probe_static tsc_probe.c -ldl -pthread
 *
 * Modes: (none) in-process, --exec, --fork, --thread, --dso <path>.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <setjmp.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef PR_SET_TSC
#define PR_SET_TSC 26
#endif
#ifndef PR_TSC_ENABLE
#define PR_TSC_ENABLE 1
#endif
#ifndef PR_TSC_SIGSEGV
#define PR_TSC_SIGSEGV 2
#endif

static sigjmp_buf jump;
static volatile sig_atomic_t caught;

static void on_segv(int signal, siginfo_t *info, void *context) {
    (void)info;
    (void)context;
    (void)signal;
    caught = 1;
    siglongjmp(jump, 1);
}

static void install_handler(void) {
    struct sigaction action;
    memset(&action, 0, sizeof action);
    action.sa_sigaction = on_segv;
    action.sa_flags = SA_SIGINFO;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGSEGV, &action, NULL) != 0) {
        perror("sigaction");
        exit(2);
    }
}

static unsigned long long read_tsc(void) {
    unsigned int low, high;
    __asm__ volatile("rdtsc" : "=a"(low), "=d"(high));
    return ((unsigned long long)high << 32) | low;
}

/* Returns 1 when the counter faulted, 0 when it returned a value. */
static int attempt_rdtsc(void) {
    caught = 0;
    if (sigsetjmp(jump, 1) == 0) {
        (void)read_tsc();
        return 0;
    }
    return 1;
}

static int set_trap(void) {
    if (prctl(PR_SET_TSC, PR_TSC_SIGSEGV) != 0) {
        printf("prctl_set_trap_failed errno=%d (%s)\n", errno, strerror(errno));
        return 0;
    }
    return 1;
}

static int set_enable(void) {
    return prctl(PR_SET_TSC, PR_TSC_ENABLE) == 0;
}

static void *thread_body(void *argument) {
    (void)argument;
    printf("thread_faulted=%d\n", attempt_rdtsc());
    return NULL;
}

int main(int argc, char **argv) {
    install_handler();
    const char *mode = argc > 1 ? argv[1] : "";

    if (strcmp(mode, "--after-exec") == 0) {
        /* This process was exec'd by a parent that set the trap. */
        int faulted = attempt_rdtsc();
        printf("mode=after-exec faulted=%d\n", faulted);
        fflush(stdout);
        /* Sequence the calls: passing both as printf arguments leaves their order unspecified,
         * which made an earlier version report a restore failure that did not happen. */
        int restored = set_enable();
        int faulted_after = attempt_rdtsc();
        printf("restore=%d faulted_after_restore=%d\n", restored, faulted_after);
        return 0;
    }

    if (!set_trap()) {
        printf("mode=%s trap_unavailable=1\n", mode[0] ? mode : "default");
        return 1;
    }
    int first_fault = attempt_rdtsc();
    printf("mode=%s trap_installed=1 faulted=%d\n", mode[0] ? mode : "default", first_fault);
    fflush(stdout);

    if (strcmp(mode, "--exec") == 0) {
        /* The setting is documented as preserved across execve; verify it here. */
        char self[4096];
        ssize_t length = readlink("/proc/self/exe", self, sizeof self - 1);
        if (length <= 0) {
            perror("readlink");
            return 2;
        }
        self[length] = 0;
        fflush(stdout);
        execl(self, self, "--after-exec", (char *)NULL);
        perror("execl");
        return 2;
    }

    if (strcmp(mode, "--fork") == 0) {
        pid_t child = fork();
        if (child == 0) {
            printf("mode=fork-child faulted=%d\n", attempt_rdtsc());
            fflush(stdout);
            _exit(0);
        }
        int status = 0;
        waitpid(child, &status, 0);
        printf("mode=fork-parent faulted=%d child_exit=%d\n", attempt_rdtsc(),
               WEXITSTATUS(status));
    } else if (strcmp(mode, "--thread") == 0) {
        pthread_t thread;
        if (pthread_create(&thread, NULL, thread_body, NULL) != 0) {
            perror("pthread_create");
            return 2;
        }
        pthread_join(thread, NULL);
    } else if (strcmp(mode, "--dso") == 0 && argc > 2) {
        void *handle = dlopen(argv[2], RTLD_NOW);
        if (handle == NULL) {
            printf("dlopen_failed=%s\n", dlerror());
        } else {
            int (*run)(void) = (int (*)(void))dlsym(handle, "run_rdtsc");
            if (run == NULL) {
                printf("dlsym_failed=%s\n", dlerror());
            } else {
                printf("dso_faulted=%d\n", run());
            }
        }
    }

    int restored = set_enable();
    int faulted_after = attempt_rdtsc();
    printf("restore=%d faulted_after_restore=%d\n", restored, faulted_after);
    return 0;
}
