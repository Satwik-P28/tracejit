# TJ-E001 reviewer public-key registration (revision 1.3.27)

Status: **PREPARED FOR THE INDEPENDENT REVIEWER. `corpus/reviewer-key.json` IS `UNPINNED`.**

This document prepares the reviewer-owned registration of the Ed25519 public key that
authenticates a clearance grant. It is a procedure for the independent reviewer only. It closes
the preparation finding; it does not pin a key and it authorises no execution.

## Ownership rule

The independent reviewer owns this registration. The operator must not generate, hold, copy,
request or write a key pair for this study. An operator-written public key would be
self-approval, which `PROTOCOL.md` §13 forbids. The secret key never enters this repository, this
host or the execution environment. Do not generate a key yourself. If you are the operator, stop
after this document: nothing else in this task belongs to you.

## What the reviewer records

Edit only `corpus/reviewer-key.json` and keep every field:

| Field | Required value |
| --- | --- |
| `study` | `"TJ-E001"` (unchanged) |
| `revision` | `"1.3.27"` (the registered study revision) |
| `status` | `"APPROVED"` when the reviewer pins the key |
| `registration_owner` | `"independent-reviewer"` (unchanged) |
| `operator_may_generate_key` | `false` (unchanged) |
| `key_id` | the reviewer's nonempty key identifier |
| `algorithm` | `"ed25519"` |
| `public_key` | 64 lowercase hexadecimal characters (32 bytes) |
| `note` | a short statement that the reviewer recorded it |

The reviewer generates the key pair offline with a tool outside this repository, keeps the
secret key offline, and writes only the public key. No private key, seed or passphrase is
recorded here.

## Checks the reviewer runs before recording

The reviewer confirms that the public key is a valid Ed25519 verification key and is not a
small-order point. `harness/signature.py` implements the same checks the grant loader uses,
including the RFC 8032 vectors. The loader `harness/grant.py::load_verification_key` refuses:

* a status other than `APPROVED`;
* an algorithm other than `ed25519`;
* a missing `key_id`;
* a `public_key` that is not 64 lowercase hexadecimal characters;
* a key that is small-order or otherwise invalid when a grant is verified.

After editing the file, the reviewer runs the read-only loader and a self-check of a detached
signature over a synthetic payload using the matching offline secret key. The reviewer also
confirms that `corpus/reviewer-key.json` contains no secret material.

## How the reviewer verifies the result

1. `harness/grant.py::load_verification_key()` returns `key_id` and `public_key` only after the
   `APPROVED` status, algorithm and 64-hex format pass.
2. `harness/grant.py::_load` requires a grant `key_id` equal to the pinned `key_id`, verifies the
   detached Ed25519 signature over the canonical payload of every `GRANT_KEYS` field except
   `signature`, and re-checks the study, record revision `1.3.27`, scope, workload order,
   repetition order, schedule digest, trial count and every frozen artifact digest.
3. `harness/signature.py` rejects small-order keys and small-order `R` points and passes the
   RFC 8032 vectors.
4. A second reviewer reproduces the pin record and the signature check from the pinned files.

## Current state

`corpus/reviewer-key.json` remains `status: UNPINNED`, `key_id: UNPINNED`, `public_key: null`.
Every production grant loader refuses with `the reviewer public key is 'UNPINNED'; no grant can
be authenticated`. This is the intended state until the independent reviewer performs the
registration. No key was generated here.
