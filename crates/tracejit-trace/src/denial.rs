//! Evidence that a failed `open` failed for a reason discretionary access control explains.
//!
//! A failed `open` is normally refused by the classifier: the trace saw only an `errno`, and an
//! `errno` is not an explanation. This module turns one narrow class into a *guardable* record by
//! establishing a fact that is **sufficient** for the failure, and that can be re-established at
//! replay without repeating the call.
//!
//! The admitted class is ordinary discretionary denial:
//!
//! * the target is absent and its parent directory's mode bits give the process neither write nor
//!   search permission (creating an entry needs both), or
//! * the target exists as a regular file whose mode bits deny the access the program asked for.
//!
//! Sufficiency is what makes this sound. An access ACL can only replace those mode bits, and the
//! presence of one is refused; an effective capability set can bypass them and must be empty; a
//! read-only mount, an immutable inode, a Landlock ruleset or a seccomp filter can only add
//! failures. If the mode bits still deny, the kernel still fails the call, whatever else changed.
//! The reverse is not claimed: a record is never made when only the `errno` suggests denial.
//!
//! The record is re-validated (`tracejit_guards::Guard::FailedOpen`) by re-reading metadata and
//! re-deriving the same predicate. The `open` itself is never retried, so validation cannot create
//! the file it is asking about, cannot change an `atime`, and cannot race another writer into
//! producing the observation it then reports.

use std::fs;
use std::path::Path;
use tracejit_effects::{
    dac_denies_create, dac_denies_read, dac_denies_write, DenialBasis, FailedOpenRead,
};
use tracejit_guards::{
    access_acl_present, credential_identity, effective_capabilities, symlink_fingerprint,
    unix_credentials,
};

/// Derive the denial record for a failed `open`/`openat`, or explain why it cannot be derived.
pub fn derive(pid: u32, path: &Path, flags: i32, errno: i32) -> Result<FailedOpenRead, String> {
    if errno != libc::EACCES && errno != libc::EPERM {
        return Err(format!(
            "errno {errno} is not a discretionary access denial, so mode bits cannot explain it"
        ));
    }
    let parent = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .ok_or_else(|| "the denied path has no parent directory".to_owned())?;
    let parent_metadata = fs::symlink_metadata(parent)
        .map_err(|error| format!("the parent directory is not observable: {error}"))?;
    if !parent_metadata.is_dir() {
        return Err("the parent of the denied path is not a directory".to_owned());
    }
    let parent_fingerprint = symlink_fingerprint(parent)
        .map_err(|error| format!("the parent directory cannot be fingerprinted: {error}"))?;
    match access_acl_present(parent) {
        Some(false) => {}
        Some(true) => {
            return Err(
                "the parent directory carries an access ACL, which can widen its mode bits"
                    .to_owned(),
            )
        }
        None => {
            return Err(
                "the parent directory's extended attributes cannot be inspected, so an access ACL \
                 cannot be ruled out"
                    .to_owned(),
            )
        }
    }
    match effective_capabilities() {
        Some(0) => {}
        Some(capabilities) => {
            return Err(format!(
                "effective capabilities {capabilities:#x} can override a discretionary denial"
            ))
        }
        None => {
            return Err(
                "the effective capability set cannot be read, so an override cannot be ruled out"
                    .to_owned(),
            )
        }
    }
    let traced = credential_identity(pid);
    let own = credential_identity(0);
    if traced.is_none() || traced != own {
        return Err(
            "the command's security identity differs from the tracer's, so the tracer's own \
             credentials do not answer its permission questions"
                .to_owned(),
        );
    }

    let target =
        match fs::symlink_metadata(path) {
            Ok(metadata) => {
                if !metadata.is_file() {
                    return Err(
                    "the denied target exists but is not a regular file; its type would have to be \
                     part of the contract"
                        .to_owned(),
                );
                }
                Some(symlink_fingerprint(path).map_err(|error| {
                    format!("the denied target cannot be fingerprinted: {error}")
                })?)
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => None,
            Err(error) => {
                return Err(format!(
                    "the denied target's state cannot be observed: {error}"
                ))
            }
        };

    let (euid, egid, groups) = unix_credentials();
    let basis = match &target {
        Some(target_fingerprint) => {
            match access_acl_present(path) {
                Some(false) => {}
                Some(true) => {
                    return Err(
                        "the denied target carries an access ACL, which can widen its mode bits"
                            .to_owned(),
                    )
                }
                None => return Err(
                    "the denied target's extended attributes cannot be inspected, so an access \
                         ACL cannot be ruled out"
                        .to_owned(),
                ),
            }
            let writes =
                flags & (libc::O_WRONLY | libc::O_RDWR | libc::O_CREAT | libc::O_TRUNC) != 0;
            let denied = if writes {
                dac_denies_write(
                    target_fingerprint.mode,
                    target_fingerprint.uid,
                    target_fingerprint.gid,
                    euid,
                    egid,
                    &groups,
                )
            } else {
                dac_denies_read(
                    target_fingerprint.mode,
                    target_fingerprint.uid,
                    target_fingerprint.gid,
                    euid,
                    egid,
                    &groups,
                )
            };
            if !denied {
                return Err(
                    "the target's mode bits permit the requested access, so the observed errno has \
                     another cause"
                        .to_owned(),
                );
            }
            DenialBasis::TargetObject
        }
        None => {
            if !dac_denies_create(
                parent_fingerprint.mode,
                parent_fingerprint.uid,
                parent_fingerprint.gid,
                euid,
                egid,
                &groups,
            ) {
                return Err(
                    "the parent directory's mode bits permit creating an entry, so the observed \
                     errno has another cause"
                        .to_owned(),
                );
            }
            DenialBasis::ParentDirectory
        }
    };

    Ok(FailedOpenRead {
        path: path.to_path_buf(),
        parent: parent.to_path_buf(),
        flags,
        errno,
        basis,
        parent_fingerprint,
        target_fingerprint: target,
        credential: traced,
    })
}
