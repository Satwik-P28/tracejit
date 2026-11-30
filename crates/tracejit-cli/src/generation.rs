//! A complete, exact historical generation store (research artifact).
//!
//! Class B recovery was the last deferred empirical question: can a retained generation be
//! reconstructed byte-for-byte after the live workspace is gone? This module answers it for an
//! explicitly bounded metadata contract.
//!
//! What a generation records:
//!
//! * the directory tree, including empty directories;
//! * regular file contents, as objects in an adaptive packed store;
//! * file type and permission bits;
//! * symbolic link targets;
//! * hard-link relationships inside the generation;
//! * the runtime that produced it (its own executable digest);
//! * named certificates, stored as objects;
//! * declared output artifacts;
//! * every object id a reconstruction needs.
//!
//! What it does **not** record, and a restore therefore cannot reproduce: owner and group ids,
//! timestamps, extended attributes, ACLs, SELinux labels, inode numbers, file flags, device nodes,
//! FIFOs, sockets, sparse layout, and content integrity beyond a digest. A generation is a
//! statement about those properties only. Restoring into a clean destination reproduces every
//! recorded property exactly; it is not a snapshot of the filesystem.
//!
//! Storage is the existing adaptive packed store: each object is stored as whichever of raw,
//! zstd, delta or zstd-delta is smallest, and a file version may be expressed as a delta against
//! the same path in the parent generation.

use anyhow::{bail, Context, Result};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::{Component, Path, PathBuf};
use tracejit_pack::{ObjectId, PackStore};

pub const GENERATION_VERSION: u32 = 1;
const GENERATIONS: &str = "generations";
const PACK: &str = "pack";

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "lowercase")]
pub enum Entry {
    Directory {
        path: String,
        mode: u32,
    },
    File {
        path: String,
        mode: u32,
        size: u64,
        digest: String,
    },
    Symlink {
        path: String,
        target: String,
    },
    Hardlink {
        path: String,
        target: String,
    },
}

impl Entry {
    pub fn path(&self) -> &str {
        match self {
            Entry::Directory { path, .. }
            | Entry::File { path, .. }
            | Entry::Symlink { path, .. }
            | Entry::Hardlink { path, .. } => path,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Reference {
    pub name: String,
    pub digest: String,
    /// Where the artifact came from. Informational: a restore does not write it back here.
    pub origin: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Generation {
    pub version: u32,
    /// Digest of this body with `id` empty. Editing any recorded property changes it.
    pub id: String,
    pub parent: Option<String>,
    pub created_unix_ms: u128,
    /// The absolute directory this generation was captured from. Informational only.
    pub source: String,
    pub entries: Vec<Entry>,
    pub runtime: Vec<Reference>,
    pub certificates: Vec<Reference>,
    pub outputs: Vec<Reference>,
    /// Every object a reconstruction reads, sorted.
    pub storage: Vec<String>,
    pub supported: Vec<String>,
    pub unsupported: Vec<String>,
}

impl Generation {
    fn digest_of(body: &Generation) -> String {
        let mut canonical = body.clone();
        canonical.id = String::new();
        let encoded = serde_json::to_vec(&canonical).unwrap_or_default();
        blake3::hash(&encoded).to_hex().to_string()
    }
}

#[derive(Debug, Serialize)]
pub struct Verification {
    pub generation: String,
    pub ok: bool,
    pub entries: usize,
    pub objects: usize,
    pub checked: Vec<String>,
    pub rejected: Vec<String>,
}

pub struct Store {
    root: PathBuf,
    pack: PackStore,
}

fn hex_digest(bytes: &[u8]) -> String {
    blake3::hash(bytes).to_hex().to_string()
}

fn unix_ms() -> u128 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_millis())
        .unwrap_or(0)
}

/// Where generations live. Separate from the execution cache on purpose: a generation store is a
/// different object with a different lifetime, and mixing them would let a cache clear delete
/// history.
pub fn default_root() -> PathBuf {
    if let Some(root) = std::env::var_os("TRACEJIT_GENERATION_DIR") {
        return PathBuf::from(root);
    }
    if let Some(home) = std::env::var_os("HOME") {
        return PathBuf::from(home).join(".cache/tracejit/generations");
    }
    PathBuf::from(".tracejit-generations")
}

fn valid_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 128
        && name
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.'))
        && name != "."
        && name != ".."
}

impl Store {
    pub fn open(root: impl Into<PathBuf>) -> Result<Self> {
        let root = root.into();
        fs::create_dir_all(root.join(GENERATIONS))
            .with_context(|| format!("cannot create {}", root.display()))?;
        let pack = PackStore::open(root.join(PACK))
            .map_err(|error| anyhow::anyhow!("cannot open the packed store: {error:?}"))?;
        Ok(Self { root, pack })
    }

    pub fn root(&self) -> &Path {
        &self.root
    }

    fn manifest_path(&self, name: &str) -> PathBuf {
        self.root.join(GENERATIONS).join(format!("{name}.json"))
    }

    /// Total encoded bytes retained: the pack plus every manifest.
    pub fn retained_bytes(&self) -> Result<(u64, u64)> {
        let pack = self.pack.physical_bytes();
        let mut manifests = 0;
        for item in fs::read_dir(self.root.join(GENERATIONS))? {
            let item = item?;
            manifests += item.metadata()?.len();
        }
        Ok((pack, manifests))
    }

    pub fn integrity(&self) -> (u64, u64, u16, usize) {
        (
            self.pack.physical_bytes(),
            self.pack.payload_bytes(),
            self.pack.max_depth(),
            self.pack.delta_count(),
        )
    }

    /// Capture `source` as generation `name`.
    ///
    /// `parent` is a generation name; when it records the same path with different content, the
    /// previous bytes are offered to the packer as a delta base. That is the only way a parent is
    /// consulted: lineage never changes what the new generation records.
    pub fn save(
        &mut self,
        name: &str,
        source: &Path,
        parent: Option<&str>,
        outputs: &[String],
        certificates: &[(String, PathBuf)],
    ) -> Result<Generation> {
        if !valid_name(name) {
            bail!("generation name {name:?} must be letters, digits, '.', '-' or '_'");
        }
        let source = source
            .canonicalize()
            .with_context(|| format!("cannot resolve {}", source.display()))?;
        if !source.is_dir() {
            bail!("{} is not a directory", source.display());
        }
        let store_root = self
            .root
            .canonicalize()
            .unwrap_or_else(|_| self.root.clone());
        let parent_generation = match parent {
            Some(parent) => Some(self.load(parent)?),
            None => None,
        };
        let bases: BTreeMap<String, String> = parent_generation
            .as_ref()
            .map(|generation| {
                generation
                    .entries
                    .iter()
                    .filter_map(|entry| match entry {
                        Entry::File { path, digest, .. } => Some((path.clone(), digest.clone())),
                        _ => None,
                    })
                    .collect()
            })
            .unwrap_or_default();

        let mut raw: Vec<(String, Entry)> = Vec::new();
        let mut links: BTreeMap<(u64, u64), String> = BTreeMap::new();
        walk(&source, &source, &store_root, &mut raw, &mut links)?;
        raw.sort_by(|left, right| left.0.cmp(&right.0));

        let mut entries = Vec::with_capacity(raw.len());
        let mut storage: BTreeSet<String> = BTreeSet::new();
        for (relative, entry) in raw {
            match entry {
                // A second name for an object already recorded in this generation is a hard link,
                // not a second copy. The first (lexicographically smallest) path is the target, so
                // restoring in sorted order always creates the target before the link.
                Entry::File {
                    mode, size, digest, ..
                } => {
                    let path = source.join(&relative);
                    let metadata = fs::metadata(&path)
                        .with_context(|| format!("cannot stat {}", path.display()))?;
                    let identity = (metadata.dev(), metadata.ino());
                    if metadata.nlink() > 1 {
                        if let Some(target) = links.get(&identity) {
                            if target != &relative {
                                entries.push(Entry::Hardlink {
                                    path: relative,
                                    target: target.clone(),
                                });
                                continue;
                            }
                        }
                    }
                    storage.insert(digest.clone());
                    entries.push(Entry::File {
                        path: relative,
                        mode,
                        size,
                        digest,
                    });
                }
                other => entries.push(other),
            }
        }

        // Re-insert file objects in sorted path order so a delta base is stable across saves.
        for entry in &entries {
            if let Entry::File { path, digest, .. } = entry {
                let bytes = fs::read(source.join(path))
                    .with_context(|| format!("cannot read {}", source.join(path).display()))?;
                if bytes.len() as u64 > tracejit_pack::MAX_DECODED {
                    bail!(
                        "{path} is {} bytes; the packed store's per-object bound is {} bytes",
                        bytes.len(),
                        tracejit_pack::MAX_DECODED
                    );
                }
                if hex_digest(&bytes) != *digest {
                    bail!("{path} changed while the generation was being captured");
                }
                let base = bases
                    .get(path)
                    .and_then(|base| ObjectId::parse(base))
                    .filter(|base| base.hex() != *digest);
                self.pack
                    .put(&bytes, base)
                    .map_err(|error| anyhow::anyhow!("cannot store {path}: {error:?}"))?;
            }
        }

        // The runtime is recorded as a reference: path plus content digest. Its bytes are not
        // retained, both because a copy of the tool in every store is pure duplication and because
        // a debug build exceeds the packed store's per-object bound. A verifier can still check
        // that the runtime it is using has the digest the generation was produced with.
        let mut runtime = Vec::new();
        if let Ok(executable) = std::env::current_exe() {
            if let Ok(bytes) = fs::read(&executable) {
                runtime.push(Reference {
                    name: "tracejit".into(),
                    digest: hex_digest(&bytes),
                    origin: executable.display().to_string(),
                });
            }
        }

        let mut certificate_refs = Vec::new();
        for (name, path) in certificates {
            if !valid_name(name) {
                bail!("certificate name {name:?} must be letters, digits, '.', '-' or '_'");
            }
            let bytes = fs::read(path)
                .with_context(|| format!("cannot read certificate {}", path.display()))?;
            let digest = hex_digest(&bytes);
            self.pack
                .put(&bytes, None)
                .map_err(|error| anyhow::anyhow!("cannot store certificate {name}: {error:?}"))?;
            storage.insert(digest.clone());
            certificate_refs.push(Reference {
                name: name.clone(),
                digest,
                origin: path.display().to_string(),
            });
        }

        let mut output_refs = Vec::new();
        for output in outputs {
            let relative = normalize_relative(output)?;
            let digest = entries
                .iter()
                .find_map(|entry| match entry {
                    Entry::File { path, digest, .. } if path == &relative => Some(digest.clone()),
                    _ => None,
                })
                .with_context(|| format!("declared output {relative} is not a file in the tree"))?;
            output_refs.push(Reference {
                name: relative.clone(),
                digest,
                origin: source.join(&relative).display().to_string(),
            });
        }

        let mut generation = Generation {
            version: GENERATION_VERSION,
            id: String::new(),
            parent: parent_generation.as_ref().map(|parent| parent.id.clone()),
            created_unix_ms: unix_ms(),
            source: source.display().to_string(),
            entries,
            runtime,
            certificates: certificate_refs,
            outputs: output_refs,
            storage: storage.iter().cloned().collect(),
            supported: vec![
                "directory structure, including empty directories".into(),
                "regular file contents".into(),
                "file type and permission bits".into(),
                "symbolic link targets".into(),
                "hard-link relationships inside the generation".into(),
                "declared output artifacts and named certificates".into(),
                "runtime references (path and digest; the runtime's bytes are not retained)".into(),
            ],
            unsupported: vec![
                "owner and group ids".into(),
                "timestamps".into(),
                "extended attributes, ACLs and security labels".into(),
                "inode numbers and file flags".into(),
                "device nodes, FIFOs and sockets".into(),
                "sparse layout".into(),
                "anything not recorded in this manifest".into(),
            ],
        };
        generation.id = Generation::digest_of(&generation);
        self.pack
            .flush()
            .map_err(|error| anyhow::anyhow!("cannot flush the packed store: {error:?}"))?;
        // The manifest is written last and atomically: a generation whose manifest exists names
        // only objects that were already flushed.
        let encoded = serde_json::to_vec_pretty(&generation)?;
        let path = self.manifest_path(name);
        let temporary = path.with_extension("json.tmp");
        fs::write(&temporary, &encoded)?;
        fs::rename(&temporary, &path)?;
        Ok(generation)
    }

    pub fn load(&self, name: &str) -> Result<Generation> {
        if !valid_name(name) {
            bail!("generation name {name:?} must be letters, digits, '.', '-' or '_'");
        }
        let path = self.manifest_path(name);
        let bytes = fs::read(&path)
            .with_context(|| format!("cannot read generation {name} ({})", path.display()))?;
        let generation: Generation = serde_json::from_slice(&bytes)
            .with_context(|| format!("generation {name} is not a valid manifest"))?;
        if generation.version != GENERATION_VERSION {
            bail!(
                "generation {name} declares version {}; this build understands {GENERATION_VERSION}",
                generation.version
            );
        }
        if generation.id != Generation::digest_of(&generation) {
            bail!("generation {name} digest does not match its body; the manifest was edited");
        }
        Ok(generation)
    }

    pub fn names(&self) -> Result<Vec<String>> {
        let mut names = Vec::new();
        for item in fs::read_dir(self.root.join(GENERATIONS))? {
            let item = item?;
            let name = item.file_name().to_string_lossy().into_owned();
            if let Some(stem) = name.strip_suffix(".json") {
                names.push(stem.to_string());
            }
        }
        names.sort();
        Ok(names)
    }

    /// Verify every recorded object and relationship without writing anything.
    pub fn verify(&mut self, name: &str) -> Result<Verification> {
        let generation = self.load(name)?;
        let mut rejected = Vec::new();
        let mut checked = Vec::new();
        for digest in &generation.storage {
            match ObjectId::parse(digest) {
                None => rejected.push(format!("object {digest} is not a valid digest")),
                Some(id) => match self.pack.get(&id) {
                    Ok(_) => checked.push(format!("object {digest} present and digest-matching")),
                    Err(error) => rejected.push(format!("object {digest}: {error:?}")),
                },
            }
        }
        let paths: BTreeSet<&str> = generation.entries.iter().map(Entry::path).collect();
        for entry in &generation.entries {
            match entry {
                Entry::Hardlink { path, target } => {
                    if !paths.contains(target.as_str()) {
                        rejected.push(format!("{path}: hard-link target {target} is not recorded"));
                    } else if path <= target {
                        rejected.push(format!(
                            "{path}: hard-link target {target} does not precede the link"
                        ));
                    }
                }
                Entry::File {
                    path,
                    digest,
                    size,
                    mode: _,
                } => {
                    if ObjectId::parse(digest).is_none() {
                        rejected.push(format!("{path}: digest {digest} is not valid"));
                    }
                    let _ = size;
                }
                Entry::Symlink { path, target } => {
                    if target.is_empty() {
                        rejected.push(format!("{path}: symlink target is empty"));
                    }
                }
                Entry::Directory { .. } => {}
            }
        }
        for reference in &generation.outputs {
            if !paths.contains(reference.name.as_str()) {
                rejected.push(format!(
                    "declared output {} is not in the tree",
                    reference.name
                ));
            }
        }
        Ok(Verification {
            generation: generation.id,
            ok: rejected.is_empty(),
            entries: generation.entries.len(),
            objects: generation.storage.len(),
            checked,
            rejected,
        })
    }

    /// Reconstruct a generation into `destination`, which must be absent or an empty directory.
    ///
    /// Every object is verified before the first byte is written. A write is re-hashed after it
    /// lands, so a short write or a failing filesystem is reported rather than left looking like a
    /// successful reconstruction. Directory modes are applied last, once the contents exist.
    pub fn restore(&mut self, name: &str, destination: &Path) -> Result<usize> {
        let generation = self.load(name)?;
        let verification = {
            let mut rejected = Vec::new();
            for digest in &generation.storage {
                match ObjectId::parse(digest) {
                    None => rejected.push(digest.clone()),
                    Some(id) => {
                        if let Err(error) = self.pack.get(&id) {
                            rejected.push(format!("{digest}: {error:?}"));
                        }
                    }
                }
            }
            rejected
        };
        if !verification.is_empty() {
            bail!(
                "generation {name} cannot be restored; {} object(s) failed verification: {}",
                verification.len(),
                verification.join(", ")
            );
        }
        if destination.exists() {
            let mut items = fs::read_dir(destination)
                .with_context(|| format!("cannot read {}", destination.display()))?;
            if items.next().is_some() {
                bail!(
                    "destination {} is not empty; refusing to restore over live data",
                    destination.display()
                );
            }
        }
        fs::create_dir_all(destination)?;

        let mut directory_modes = Vec::new();
        for entry in &generation.entries {
            let path = destination.join(entry.path());
            match entry {
                Entry::Directory { mode, .. } => {
                    fs::create_dir_all(&path)
                        .with_context(|| format!("cannot create {}", path.display()))?;
                    directory_modes.push((path, *mode));
                }
                Entry::File {
                    mode, digest, size, ..
                } => {
                    if let Some(parent) = path.parent() {
                        fs::create_dir_all(parent)?;
                    }
                    let bytes = self
                        .pack
                        .get(&ObjectId::parse(digest).context("invalid object id")?)
                        .map_err(|error| anyhow::anyhow!("cannot read {digest}: {error:?}"))?;
                    if bytes.len() as u64 != *size {
                        bail!(
                            "{} recorded {} bytes but the object decodes to {}",
                            path.display(),
                            size,
                            bytes.len()
                        );
                    }
                    if hex_digest(&bytes) != *digest {
                        bail!("{} does not match its recorded digest", path.display());
                    }
                    fs::write(&path, &bytes)
                        .with_context(|| format!("cannot write {}", path.display()))?;
                    let written = fs::read(&path)?;
                    if hex_digest(&written) != *digest {
                        bail!("{} did not verify after writing", path.display());
                    }
                    fs::set_permissions(&path, fs::Permissions::from_mode(*mode))?;
                }
                Entry::Symlink { target, .. } => {
                    if let Some(parent) = path.parent() {
                        fs::create_dir_all(parent)?;
                    }
                    std::os::unix::fs::symlink(target, &path)
                        .with_context(|| format!("cannot create symlink {}", path.display()))?;
                }
                Entry::Hardlink { target, .. } => {
                    let source = destination.join(target);
                    if !source.exists() {
                        bail!(
                            "{}: hard-link target {} was not restored",
                            path.display(),
                            source.display()
                        );
                    }
                    fs::hard_link(&source, &path)
                        .with_context(|| format!("cannot link {}", path.display()))?;
                }
            }
        }
        // Deepest first, so tightening a parent never blocks writing a child.
        directory_modes.sort_by(|left, right| {
            right
                .0
                .components()
                .count()
                .cmp(&left.0.components().count())
        });
        for (path, mode) in directory_modes {
            fs::set_permissions(&path, fs::Permissions::from_mode(mode))?;
        }
        Ok(generation.entries.len())
    }

    /// The decoded size of every object a generation needs, for accounting.
    pub fn logical_bytes(&mut self, name: &str) -> Result<u64> {
        let generation = self.load(name)?;
        let mut total = 0;
        for entry in &generation.entries {
            if let Entry::File { size, .. } = entry {
                total += size;
            }
        }
        Ok(total)
    }
}

fn normalize_relative(path: &str) -> Result<String> {
    let candidate = Path::new(path);
    if candidate.is_absolute() {
        bail!("{path} must be relative to the generation root");
    }
    let mut parts = Vec::new();
    for component in candidate.components() {
        match component {
            Component::Normal(part) => parts.push(part.to_string_lossy().into_owned()),
            Component::CurDir => {}
            _ => bail!("{path} must not contain '..' or a root"),
        }
    }
    if parts.is_empty() {
        bail!("{path} names the generation root");
    }
    Ok(parts.join("/"))
}

fn walk(
    root: &Path,
    directory: &Path,
    store_root: &Path,
    entries: &mut Vec<(String, Entry)>,
    links: &mut BTreeMap<(u64, u64), String>,
) -> Result<()> {
    let mut children: Vec<PathBuf> = fs::read_dir(directory)?
        .map(|item| item.map(|item| item.path()))
        .collect::<std::io::Result<Vec<_>>>()?;
    children.sort();
    for path in children {
        // Never capture the store into itself.
        if path
            .canonicalize()
            .map(|value| value.starts_with(store_root))
            .unwrap_or(false)
        {
            continue;
        }
        let relative = path
            .strip_prefix(root)
            .unwrap_or(&path)
            .to_string_lossy()
            .replace('\\', "/");
        let metadata = fs::symlink_metadata(&path)?;
        let file_type = metadata.file_type();
        if file_type.is_dir() {
            entries.push((
                relative.clone(),
                Entry::Directory {
                    path: relative,
                    mode: metadata.mode() & 0o7777,
                },
            ));
            walk(root, &path, store_root, entries, links)?;
        } else if file_type.is_symlink() {
            let target = fs::read_link(&path)?;
            entries.push((
                relative.clone(),
                Entry::Symlink {
                    path: relative,
                    target: target.to_string_lossy().into_owned(),
                },
            ));
        } else if file_type.is_file() {
            let bytes = fs::read(&path)?;
            let digest = hex_digest(&bytes);
            let identity = (metadata.dev(), metadata.ino());
            links.entry(identity).or_insert_with(|| relative.clone());
            entries.push((
                relative.clone(),
                Entry::File {
                    path: relative,
                    mode: metadata.mode() & 0o7777,
                    size: bytes.len() as u64,
                    digest,
                },
            ));
        } else {
            bail!(
                "{} is not a regular file, directory or symlink; this generation format does not record device nodes, FIFOs or sockets",
                path.display()
            );
        }
    }
    Ok(())
}

/// A streaming digest of a directory's recorded properties, for comparing two restores.
pub fn tree_digest(directory: &Path) -> Result<String> {
    let mut entries = Vec::new();
    let mut links = BTreeMap::new();
    let store_root = PathBuf::from("\u{0}never");
    walk(directory, directory, &store_root, &mut entries, &mut links)?;
    entries.sort_by(|left, right| left.0.cmp(&right.0));
    let mut hasher = blake3::Hasher::new();
    for (path, entry) in entries {
        hasher.update(path.as_bytes());
        match entry {
            Entry::Directory { mode, .. } => {
                hasher.update(b"D");
                hasher.update(&mode.to_le_bytes());
            }
            Entry::File {
                mode, digest, size, ..
            } => {
                hasher.update(b"F");
                hasher.update(&mode.to_le_bytes());
                hasher.update(&size.to_le_bytes());
                hasher.update(digest.as_bytes());
            }
            Entry::Symlink { target, .. } => {
                hasher.update(b"L");
                hasher.update(target.as_bytes());
            }
            Entry::Hardlink { target, .. } => {
                hasher.update(b"H");
                hasher.update(target.as_bytes());
            }
        }
    }
    Ok(hasher.finalize().to_hex().to_string())
}
