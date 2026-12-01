//! A minimal, strong declared-input action cache.
//!
//! This is *benchmark equipment*, not part of the tracejit product. It exists so Phase 11 can
//! compare TraceJIT against a baseline built with the same care and no artificial inefficiency, in
//! the style of the Bazel Remote Execution API:
//!
//! * `Action`       -> the action key: command, working directory, relevant environment, inputs.
//! * `Command`      -> the argv that actually runs.
//! * `Input root` -> the declared input files, hashed exactly over full content. A size, mtime,
//!   inode or ctime match never authorises reuse.
//! * `ActionResult` -> exit status, both command streams and the declared output files, stored as
//!   content-addressed objects and re-verified against their digest on every read.
//!
//! What it deliberately does not do, because that is the comparison: it discovers nothing. Every
//! input, output and relevant environment variable must be declared. Anything undeclared is
//! invisible to the key and can therefore go stale. That is the declared-input contract.
//!
//!   declared-cache run --cache DIR [--input F]... [--output G]... [--input-env K]...
//!                      [--replay-streams] -- CMD ARGS...
//!   declared-cache session --cache DIR [--replay-streams]     (JSON lines on stdin/stdout)
//!
//! Stream handling, because the payload is often binary (compressed data is not UTF-8):
//!   * `run` without `--replay-streams`: the command's streams are forwarded on a miss, and the
//!     report is a single JSON line on stdout.
//!   * `run` with `--replay-streams`: a hit replays the recorded streams on stdout/stderr and the
//!     report moves to stderr, so stdout stays byte-exact.
//!   * `session`: the session channel *is* stdout, so command streams are never written there; on a
//!     miss they go to stderr, and on a hit `--replay-streams` writes the recorded stdout to stderr.

use std::collections::BTreeMap;
use std::ffi::OsString;
use std::fs;
use std::io::{self, BufRead, Read, Write};
use std::os::unix::process::ExitStatusExt;
use std::path::{Path, PathBuf};
use std::process::{Command, ExitStatus, Stdio};
use std::time::Instant;

use serde::{Deserialize, Serialize};

/// Domain separation: a digest from this scheme is never interchangeable with any other BLAKE3 use.
const ACTION_DOMAIN: &[u8] = b"declared-action-v1";

#[derive(Debug, Clone, Deserialize, Serialize)]
struct Request {
    argv: Vec<String>,
    #[serde(default)]
    cwd: Option<String>,
    #[serde(default)]
    inputs: Vec<String>,
    /// Paths whose *absence* is a declared observation. A negative probe is an input like any
    /// other: if the path appears, the action must miss. Declaring it is what separates a complete
    /// contract from the intentionally incomplete negative control.
    #[serde(default)]
    absent: Vec<String>,
    /// Paths that may or may not exist, whose content is an input when they do. This is the honest
    /// form of a declared contract for an optional configuration file: presence, absence and bytes
    /// are three different states, and a contract that models only two of them is wrong.
    #[serde(default)]
    optional: Vec<String>,
    /// Directories whose *membership* is a declared observation. Names only, sorted: a directory
    /// listing is not the contents of the entries, and hashing contents here is exactly the
    /// conservative error the oracle arm exists to avoid.
    #[serde(default)]
    dir_names: Vec<String>,
    #[serde(default)]
    outputs: Vec<String>,
    /// Names of environment variables that participate in the action identity.
    #[serde(default)]
    input_env: Vec<String>,
    #[serde(default)]
    env: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ActionResult {
    exit_code: Option<i32>,
    exit_signal: Option<i32>,
    /// Command streams live in the CAS by digest; a binary stream has no business being a String.
    stdout_digest: String,
    stderr_digest: String,
    outputs: Vec<RecordedOutput>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct RecordedOutput {
    path: String,
    digest: String,
    len: u64,
}

#[derive(Debug, Serialize)]
struct Response {
    decision: &'static str,
    action: String,
    elapsed_ns: u64,
    exit_code: Option<i32>,
    stdout_len: usize,
    stderr_len: usize,
    hits: u64,
    misses: u64,
}

// ---------------------------------------------------------------------------------------------
// Store
// ---------------------------------------------------------------------------------------------

struct Store {
    root: PathBuf,
    hits: u64,
    misses: u64,
}

impl Store {
    fn open(root: &Path) -> io::Result<Self> {
        fs::create_dir_all(root.join("cas"))?;
        fs::create_dir_all(root.join("actions"))?;
        Ok(Self {
            root: root.to_path_buf(),
            hits: 0,
            misses: 0,
        })
    }

    fn action_path(&self, key: &str) -> PathBuf {
        self.root.join("actions").join(&key[..2]).join(key)
    }

    fn cas_path(&self, digest: &str) -> PathBuf {
        self.root.join("cas").join(&digest[..2]).join(digest)
    }

    fn load_action(&self, key: &str) -> Option<ActionResult> {
        serde_json::from_slice(&fs::read(self.action_path(key)).ok()?).ok()
    }

    fn save_action(&self, key: &str, result: &ActionResult) -> io::Result<()> {
        let path = self.action_path(key);
        fs::create_dir_all(path.parent().unwrap())?;
        let bytes = serde_json::to_vec(result)?;
        let tmp = path.with_extension("tmp");
        fs::write(&tmp, &bytes)?;
        fs::rename(&tmp, &path)
    }

    fn put_object(&self, digest: &str, bytes: &[u8]) -> io::Result<()> {
        let path = self.cas_path(digest);
        if path.exists() {
            return Ok(());
        }
        fs::create_dir_all(path.parent().unwrap())?;
        let tmp = path.with_extension("tmp");
        fs::write(&tmp, bytes)?;
        fs::rename(&tmp, &path)
    }

    fn get_object(&self, digest: &str) -> io::Result<Vec<u8>> {
        let bytes = fs::read(self.cas_path(digest))?;
        // Exact verification on every read: a corrupted CAS entry is a miss, never stale output.
        let actual = blake3::hash(&bytes).to_hex();
        if actual.as_str() != digest {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                format!("CAS entry {digest} hashes to {actual}"),
            ));
        }
        Ok(bytes)
    }
}

// ---------------------------------------------------------------------------------------------
// Hashing and identity
// ---------------------------------------------------------------------------------------------

fn hash_file(path: &Path) -> io::Result<(blake3::Hash, u64)> {
    let mut file = fs::File::open(path)?;
    let mut hasher = blake3::Hasher::new();
    let mut buffer = vec![0u8; 1 << 20];
    let mut total = 0u64;
    loop {
        let read = file.read(&mut buffer)?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read]);
        total += read as u64;
    }
    Ok((hasher.finalize(), total))
}

/// Length-prefixed field ingest, so adjacent fields cannot be re-partitioned into a different
/// request with the same byte stream.
fn field(hasher: &mut blake3::Hasher, bytes: &[u8]) {
    hasher.update(&(bytes.len() as u64).to_le_bytes());
    hasher.update(bytes);
}

fn resolve_executable(argv0: &str) -> io::Result<PathBuf> {
    if argv0.contains('/') {
        return Ok(PathBuf::from(argv0));
    }
    let path = std::env::var_os("PATH").unwrap_or_default();
    for dir in path.to_string_lossy().split(':') {
        let candidate = Path::new(dir).join(argv0);
        if candidate.is_file() {
            return Ok(candidate);
        }
    }
    Err(io::Error::new(
        io::ErrorKind::NotFound,
        format!("cannot resolve executable {argv0}"),
    ))
}

fn compute_key(request: &Request, cwd: &Path) -> io::Result<String> {
    let mut hasher = blake3::Hasher::new();
    field(&mut hasher, ACTION_DOMAIN);
    field(&mut hasher, cwd.to_string_lossy().as_bytes());

    for arg in &request.argv {
        field(&mut hasher, b"argv");
        field(&mut hasher, arg.as_bytes());
    }

    let exe = resolve_executable(&request.argv[0])?;
    let (exe_digest, _) = hash_file(&exe)?;
    field(&mut hasher, b"exe");
    field(&mut hasher, exe_digest.to_hex().as_bytes());

    let mut names: Vec<&String> = request.input_env.iter().collect();
    names.sort();
    for name in names {
        let value = match request.env.get(name) {
            Some(value) => value.clone(),
            None => std::env::var(name).unwrap_or_default(),
        };
        field(&mut hasher, b"env");
        field(&mut hasher, name.as_bytes());
        field(&mut hasher, value.as_bytes());
    }

    for input in &request.inputs {
        let path = absolute(input, cwd);
        let (digest, _) = hash_file(&path)?;
        field(&mut hasher, b"input");
        field(&mut hasher, input.as_bytes());
        field(&mut hasher, digest.to_hex().as_bytes());
    }

    for absent in &request.absent {
        field(&mut hasher, b"absent");
        field(&mut hasher, absent.as_bytes());
        let state: &[u8] = if absolute(absent, cwd).exists() {
            b"present"
        } else {
            b"absent"
        };
        field(&mut hasher, state);
    }

    for optional in &request.optional {
        field(&mut hasher, b"optional");
        field(&mut hasher, optional.as_bytes());
        match hash_file(&absolute(optional, cwd)) {
            Ok((digest, _)) => {
                field(&mut hasher, b"present");
                field(&mut hasher, digest.to_hex().as_bytes());
            }
            Err(error) if error.kind() == io::ErrorKind::NotFound => {
                field(&mut hasher, b"absent");
            }
            Err(error) => return Err(error),
        }
    }

    for directory in &request.dir_names {
        field(&mut hasher, b"dir-names");
        field(&mut hasher, directory.as_bytes());
        let mut names: Vec<String> = fs::read_dir(absolute(directory, cwd))?
            .filter_map(|entry| entry.ok())
            .map(|entry| entry.file_name().to_string_lossy().into_owned())
            .collect();
        names.sort();
        for name in names {
            field(&mut hasher, name.as_bytes());
        }
    }

    let mut outputs: Vec<&String> = request.outputs.iter().collect();
    outputs.sort();
    for output in outputs {
        field(&mut hasher, b"output");
        field(&mut hasher, output.as_bytes());
    }

    Ok(hasher.finalize().to_hex().to_string())
}

fn absolute(path: &str, cwd: &Path) -> PathBuf {
    if Path::new(path).is_absolute() {
        PathBuf::from(path)
    } else {
        cwd.join(path)
    }
}

// ---------------------------------------------------------------------------------------------
// Execution
// ---------------------------------------------------------------------------------------------

fn collect_outputs(
    request: &Request,
    cwd: &Path,
    store: &Store,
) -> io::Result<Vec<RecordedOutput>> {
    let mut recorded = Vec::new();
    for output in &request.outputs {
        let path = absolute(output, cwd);
        let bytes = fs::read(&path)?;
        let digest = blake3::hash(&bytes).to_hex().to_string();
        store.put_object(&digest, &bytes)?;
        recorded.push(RecordedOutput {
            path: output.clone(),
            digest,
            len: bytes.len() as u64,
        });
    }
    Ok(recorded)
}

fn restore_outputs(cwd: &Path, result: &ActionResult, store: &Store) -> io::Result<()> {
    for output in &result.outputs {
        let bytes = store.get_object(&output.digest)?;
        let path = absolute(&output.path, cwd);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        let tmp = path.with_extension("declared-restore-tmp");
        fs::write(&tmp, &bytes)?;
        fs::rename(&tmp, &path)?;
    }
    Ok(())
}

fn run_command(request: &Request, cwd: &Path) -> io::Result<(ExitStatus, Vec<u8>, Vec<u8>)> {
    let mut command = Command::new(&request.argv[0]);
    command.args(&request.argv[1..]).current_dir(cwd);
    for name in &request.input_env {
        if let Some(value) = request.env.get(name) {
            command.env(name, value);
        }
    }
    command.stdin(Stdio::null());
    let output = command.output()?;
    Ok((output.status, output.stdout, output.stderr))
}

struct Execution {
    response: Response,
}

fn execute(
    request: &Request,
    store: &mut Store,
    replay_streams: bool,
    session_mode: bool,
) -> io::Result<Execution> {
    let started = Instant::now();
    let cwd = match &request.cwd {
        Some(dir) => PathBuf::from(dir),
        None => std::env::current_dir()?,
    };
    let key = compute_key(request, &cwd)?;

    let mut replay: Option<(Vec<u8>, Vec<u8>)> = None;
    let mut decision = "Miss";
    if let Some(result) = store.load_action(&key) {
        let intact = store.get_object(&result.stdout_digest).is_ok()
            && store.get_object(&result.stderr_digest).is_ok()
            && result
                .outputs
                .iter()
                .all(|output| store.get_object(&output.digest).is_ok());
        if intact {
            if replay_streams {
                replay = Some((
                    store.get_object(&result.stdout_digest)?,
                    store.get_object(&result.stderr_digest)?,
                ));
            }
            restore_outputs(&cwd, &result, store)?;
            store.hits += 1;
            decision = "Hit";
            let (stdout_len, stderr_len) = replay
                .as_ref()
                .map(|(out, err)| (out.len(), err.len()))
                .unwrap_or((0, 0));
            if let Some((out, err)) = &replay {
                if session_mode {
                    // The session channel is stdout; payload goes to stderr.
                    io::stderr().write_all(out)?;
                    if !err.is_empty() {
                        io::stderr().write_all(err)?;
                    }
                } else {
                    io::stdout().write_all(out)?;
                    io::stdout().flush()?;
                    io::stderr().write_all(err)?;
                    io::stderr().flush()?;
                }
            }
            return Ok(Execution {
                response: Response {
                    decision,
                    action: key,
                    elapsed_ns: started.elapsed().as_nanos() as u64,
                    exit_code: result.exit_code,
                    stdout_len,
                    stderr_len,
                    hits: store.hits,
                    misses: store.misses,
                },
            });
        }
    }

    store.misses += 1;
    let (status, stdout, stderr) = run_command(request, &cwd)?;
    let stdout_digest = blake3::hash(&stdout).to_hex().to_string();
    let stderr_digest = blake3::hash(&stderr).to_hex().to_string();
    store.put_object(&stdout_digest, &stdout)?;
    store.put_object(&stderr_digest, &stderr)?;
    let outputs = collect_outputs(request, &cwd, store)?;
    let result = ActionResult {
        exit_code: status.code(),
        exit_signal: status.signal(),
        stdout_digest,
        stderr_digest,
        outputs,
    };
    store.save_action(&key, &result)?;
    if session_mode {
        // Never pollute the session channel: the command's own streams go to stderr.
        io::stderr().write_all(&stdout)?;
        io::stderr().write_all(&stderr)?;
    } else {
        io::stdout().write_all(&stdout)?;
        io::stdout().flush()?;
        io::stderr().write_all(&stderr)?;
        io::stderr().flush()?;
    }

    Ok(Execution {
        response: Response {
            decision,
            action: key,
            elapsed_ns: started.elapsed().as_nanos() as u64,
            exit_code: result.exit_code,
            stdout_len: stdout.len(),
            stderr_len: stderr.len(),
            hits: store.hits,
            misses: store.misses,
        },
    })
}

// ---------------------------------------------------------------------------------------------
// Session
// ---------------------------------------------------------------------------------------------

fn session(cache: &Path, replay_streams: bool) -> io::Result<()> {
    let mut store = Store::open(cache)?;
    let stdin = io::stdin();
    let mut stdout = io::stdout().lock();
    for line in stdin.lock().lines() {
        let line = line?;
        if line.trim().is_empty() {
            continue;
        }
        let encoded = match serde_json::from_str::<Request>(&line) {
            Ok(request) => match execute(&request, &mut store, replay_streams, true) {
                Ok(execution) => serde_json::to_string(&execution.response)?,
                // Fail closed: a request whose key cannot be established never serves output.
                Err(error) => format!(
                    "{{\"decision\":\"Error\",\"detail\":{}}}",
                    serde_json::to_string(&error.to_string())?
                ),
            },
            Err(error) => format!(
                "{{\"decision\":\"Error\",\"detail\":{}}}",
                serde_json::to_string(&error.to_string())?
            ),
        };
        stdout.write_all(encoded.as_bytes())?;
        stdout.write_all(b"\n")?;
        stdout.flush()?;
    }
    Ok(())
}

// ---------------------------------------------------------------------------------------------
// CLI
// ---------------------------------------------------------------------------------------------

fn usage() -> ! {
    eprintln!(
        "usage:\n  declared-cache run --cache DIR [--input F]... [--absent P]... [--optional O]... \
[--dir-names D]... [--output G]... [--input-env K]... [--replay-streams] -- CMD [ARGS]...\n  \
declared-cache session --cache DIR [--replay-streams]\n"
    );
    std::process::exit(2)
}

fn main() -> io::Result<()> {
    let mut args: Vec<OsString> = std::env::args_os().skip(1).collect();
    if args.is_empty() {
        usage();
    }
    let mode = args.remove(0).to_string_lossy().into_owned();
    let mut cache: Option<PathBuf> = None;
    let mut inputs = Vec::new();
    let mut outputs = Vec::new();
    let mut input_env = Vec::new();
    let mut absent = Vec::new();
    let mut optional = Vec::new();
    let mut dir_names = Vec::new();
    let mut replay_streams = false;
    let mut command: Vec<String> = Vec::new();

    let mut index = 0;
    while index < args.len() {
        let arg = args[index].to_string_lossy().into_owned();
        match arg.as_str() {
            "--cache" => {
                index += 1;
                cache = Some(PathBuf::from(&args[index]));
            }
            "--input" => {
                index += 1;
                inputs.push(args[index].to_string_lossy().into_owned());
            }
            "--output" => {
                index += 1;
                outputs.push(args[index].to_string_lossy().into_owned());
            }
            "--input-env" => {
                index += 1;
                input_env.push(args[index].to_string_lossy().into_owned());
            }
            "--absent" => {
                index += 1;
                absent.push(args[index].to_string_lossy().into_owned());
            }
            "--optional" => {
                index += 1;
                optional.push(args[index].to_string_lossy().into_owned());
            }
            "--dir-names" => {
                index += 1;
                dir_names.push(args[index].to_string_lossy().into_owned());
            }
            "--replay-streams" => replay_streams = true,
            "--" => {
                command = args[index + 1..]
                    .iter()
                    .map(|value| value.to_string_lossy().into_owned())
                    .collect();
                break;
            }
            other => {
                eprintln!("unknown argument {other}");
                usage();
            }
        }
        index += 1;
    }

    let cache = cache.unwrap_or_else(|| PathBuf::from("/tmp/declared-cache"));
    match mode.as_str() {
        "session" => session(&cache, replay_streams),
        "run" => {
            if command.is_empty() {
                usage();
            }
            let mut store = Store::open(&cache)?;
            let request = Request {
                argv: command,
                cwd: None,
                inputs,
                absent,
                optional,
                dir_names,
                outputs,
                input_env,
                env: BTreeMap::new(),
            };
            let execution = execute(&request, &mut store, replay_streams, false)?;
            let encoded = serde_json::to_string(&execution.response)?;
            // With `--replay-streams` stdout belongs to the command's captured bytes.
            if replay_streams {
                eprintln!("{encoded}");
            } else {
                println!("{encoded}");
            }
            Ok(())
        }
        _ => usage(),
    }
}
