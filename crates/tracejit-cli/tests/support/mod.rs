//! Child-local descriptor isolation for tests that do not intentionally inherit FDs.
use std::fs;
use std::os::unix::process::CommandExt;
use std::process::Command;

pub fn isolated(mut command: Command) -> Command {
    without_inherited_descriptors(&mut command);
    command
}

fn without_inherited_descriptors(command: &mut Command) {
    let limit = descriptor_limit();
    // SAFETY: the closure runs between fork and exec in the child. It issues only the
    // `close_range`/`fcntl` syscalls, allocates nothing and takes no lock, so it is
    // async-signal-safe and cannot interact with a lock another thread held at `fork`.
    unsafe {
        command.pre_exec(move || {
            mark_above_stderr_close_on_exec(limit);
            Ok(())
        });
    }
}

/// Sets `FD_CLOEXEC` on every descriptor at or above 3 in the calling process.
///
/// Called only from `pre_exec`, where the calling process is the freshly forked child.
fn mark_above_stderr_close_on_exec(limit: u32) {
    let first = 3_u32;
    // SAFETY: `close_range` rewrites descriptor flags and borrows no memory from Rust.
    let flagged = unsafe {
        libc::syscall(
            libc::SYS_close_range,
            first,
            u32::MAX,
            libc::CLOSE_RANGE_CLOEXEC,
        )
    };
    if flagged == 0 {
        return;
    }
    // `close_range` arrived in Linux 5.9 and `CLOSE_RANGE_CLOEXEC` in 5.11. On an older kernel the
    // loop is still race-free for the same reason the syscall is: it runs in the forked child,
    // which has one thread, so no slot can be closed or reused between `F_GETFD` and `F_SETFD`.
    // It walks to `RLIMIT_NOFILE`, above which no descriptor can exist, so nothing escapes it.
    for fd in first..limit {
        let fd = fd as i32;
        // SAFETY: F_GETFD/F_SETFD only read or set descriptor flags; EBADF means an empty slot.
        let flags = unsafe { libc::fcntl(fd, libc::F_GETFD) };
        if flags < 0 || flags & libc::FD_CLOEXEC != 0 {
            continue;
        }
        // SAFETY: the descriptor is open, so its descriptor flags can be updated.
        unsafe {
            libc::fcntl(fd, libc::F_SETFD, flags | libc::FD_CLOEXEC);
        }
    }
}

/// The first descriptor number that cannot exist in this process.
///
/// Read before the fork: the fallback sweep has to reach the highest possible descriptor, and
/// resolving `RLIM_INFINITY` means reading `/proc/sys/fs/nr_open`, which the child must not do
/// because it is not async-signal-safe.
fn descriptor_limit() -> u32 {
    let mut limit = libc::rlimit {
        rlim_cur: 0,
        rlim_max: 0,
    };
    // SAFETY: getrlimit writes the limits into the struct it is given.
    if unsafe { libc::getrlimit(libc::RLIMIT_NOFILE, &mut limit) } != 0 {
        return 1 << 20;
    }
    let limit = if limit.rlim_cur == libc::RLIM_INFINITY {
        fs::read_to_string("/proc/sys/fs/nr_open")
            .ok()
            .and_then(|value| value.trim().parse::<u64>().ok())
            .unwrap_or(1 << 20)
    } else {
        limit.rlim_cur
    };
    u32::try_from(limit).unwrap_or(u32::MAX).max(1 << 10)
}
