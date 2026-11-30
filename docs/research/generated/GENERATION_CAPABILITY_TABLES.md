# Host capability and isolation matrix (generated)

Source: `benchmarks/results/generations/capabilities.json`, kernel `7.0.0-38-generic`, probed 2026-11-30T00:28:38Z.

## Filesystems

| probe root | mount point | fstype | free |
| --- | --- | --- | --- |
| scratch | / | overlay | 9.7 GiB |
| workspace | /workspace | ext4 | 6.7 GiB |


## Mechanisms

| mechanism | available | detail |
| --- | --- | --- |
| reflink @ scratch | no | Operation not supported |
| reflink @ workspace | no | Operation not supported |
| fs-verity @ scratch | no | FS_IOC_ENABLE_VERITY failed: errno 25 |
| fs-verity @ workspace | no | FS_IOC_ENABLE_VERITY failed: errno 95 |
| unprivileged user namespace | yes | read-only bind mount: True |
| overlayfs in user namespace | no | mount: /tmp/generations-capabilities/overlay/overlay/merged: wrong fs type, bad option, bad superblock on overlay, missi |
| chattr +i | no | chattr: Operation not permitted while setting flags on /tmp/generations-capabilities/.immutable-probe |


## Isolation of a materialised generation from an external writer

| strategy | available | declared immutability | in-place write visible | rename+replace visible | truncate visible | generation writable by owner |
| --- | --- | --- | --- | --- | --- | --- |
| copy | yes | advisory (write bits cleared; owner can restore them) | False | False | False | False |
| hardlink | yes | none (shares the live inode; in-place writes are visible) | True | False | False | True |
| reflink | no | FICLONE failed: errno 95 | - | - | - | - |
| verity | no | FS_IOC_ENABLE_VERITY failed: errno 25 | - | - | - | - |
