---- MODULE restore_crash ----
\* Multi-output restore under soft failure vs hard kill.
\* Soft failure (injected precondition): must roll back to the caller's workspace.
\* Hard kill between renames: may leave a mixed workspace (documented limitation).
\* Re-execution after mixed state must not silently serve a wrong Obs as a hit
\* without guards — modeled here as "next_run_safe" when mixed is detected or
\* destinations are re-validated.
\*
\* Product addition (TRA-26): durable per-pid restore-intent refuses the next HIT
\* when the writer pid is dead (see scripts/modelcheck restore_intent machine).
\*
\* Write-ahead ordering (Phase AF2): the intent is persisted BEFORE the first
\* hard-link backup exists, and it names every backup the restore will create.
\* A backup is therefore never unnamed, so a killed restore cannot leave a second
\* link that recovery cannot find. `WriteAhead` states the property; `backups` and
\* `intent` are the only state it needs. The phases below are
\*   Validate -> Stage -> Intent -> Backup -> Apply -> Done
\* and no transition creates a backup while the intent is absent.
\*
\* NOT a full-system proof. Maps to crates/tracejit-cache restore_outputs.

EXTENDS Naturals, TLC

CONSTANTS Outputs  \* e.g. {"a", "b"}; the backup bound below assumes two outputs

VARIABLES
  phase,           \* "Validate" | "Stage" | "Intent" | "Backup" | "Apply" | "Done" | "RolledBack" | "Killed"
  applied,         \* subset of Outputs already renamed
  caller,          \* caller's bytes tag per output: "user" | "cached"
  workspace,       \* current tags
  exposed,         \* whether cached Obs was exposed to the caller
  kill_armed,
  intent,          \* durable restore-intent present
  backups          \* hard-link backup files that currently exist

TypeOK ==
  /\ phase \in {"Validate", "Stage", "Intent", "Backup", "Apply", "Done", "RolledBack", "Killed"}
  /\ applied \subseteq Outputs
  /\ caller \in [Outputs -> {"user", "cached"}]
  /\ workspace \in [Outputs -> {"user", "cached"}]
  /\ exposed \in BOOLEAN
  /\ kill_armed \in BOOLEAN
  /\ intent \in BOOLEAN
  /\ backups \in 0..2

Init ==
  /\ phase = "Validate"
  /\ applied = {}
  /\ caller = [o \in Outputs |-> "user"]
  /\ workspace = [o \in Outputs |-> "user"]
  /\ exposed = FALSE
  /\ kill_armed \in BOOLEAN
  /\ intent = FALSE
  /\ backups = 0

ValidateToStage ==
  /\ phase = "Validate"
  /\ phase' = "Stage"
  /\ UNCHANGED <<applied, caller, workspace, exposed, kill_armed, intent, backups>>

\* Persist the intent, naming every backup the next phase will create.
StageToIntent ==
  /\ phase = "Stage"
  /\ intent' = TRUE
  /\ phase' = "Intent"
  /\ UNCHANGED <<applied, caller, workspace, exposed, kill_armed, backups>>

\* The intent already exists, so a backup can never be orphaned.
FirstBackup ==
  /\ phase = "Intent"
  /\ intent
  /\ backups = 0
  /\ backups' = 1
  /\ phase' = "Backup"
  /\ UNCHANGED <<applied, caller, workspace, exposed, kill_armed, intent>>

MoreBackups ==
  /\ phase = "Backup"
  /\ backups > 0
  /\ backups < 2
  /\ backups' = backups + 1
  /\ UNCHANGED <<phase, applied, caller, workspace, exposed, kill_armed, intent>>

StartApply ==
  /\ phase = "Backup"
  /\ backups = 2
  /\ phase' = "Apply"
  /\ UNCHANGED <<applied, caller, workspace, exposed, kill_armed, intent, backups>>

ApplyOne ==
  /\ phase = "Apply"
  /\ \E o \in Outputs \ applied :
       /\ applied' = applied \cup {o}
       /\ workspace' = [workspace EXCEPT ![o] = "cached"]
       /\ UNCHANGED <<phase, caller, exposed, kill_armed, intent, backups>>

\* Backups are removed while the intent still names them.
RemoveBackup ==
  /\ phase = "Apply"
  /\ applied = Outputs
  /\ backups > 0
  /\ backups' = backups - 1
  /\ UNCHANGED <<phase, applied, caller, workspace, exposed, kill_armed, intent>>

\* Only after every backup is gone is the intent cleared and the result exposed.
Finish ==
  /\ phase = "Apply"
  /\ applied = Outputs
  /\ backups = 0
  /\ intent
  /\ phase' = "Done"
  /\ intent' = FALSE
  /\ exposed' = TRUE
  /\ UNCHANGED <<applied, caller, workspace, kill_armed, backups>>

SoftFailRollback ==
  /\ phase = "Apply"
  /\ applied # {}
  /\ applied # Outputs
  /\ ~kill_armed
  /\ phase' = "RolledBack"
  /\ workspace' = caller
  /\ applied' = {}
  /\ exposed' = FALSE
  /\ intent' = FALSE
  /\ backups' = 0
  /\ UNCHANGED <<caller, kill_armed>>

\* A kill can land in any phase. It leaves whatever the intent and links were, and
\* it never exposes a result.
Kill ==
  /\ kill_armed
  /\ phase \in {"Stage", "Intent", "Backup", "Apply"}
  /\ phase' = "Killed"
  /\ exposed' = FALSE
  /\ UNCHANGED <<applied, caller, workspace, kill_armed, intent, backups>>

Next ==
  \/ ValidateToStage \/ StageToIntent \/ FirstBackup \/ MoreBackups \/ StartApply
  \/ ApplyOne \/ RemoveBackup \/ Finish \/ SoftFailRollback \/ Kill

\* A backup link always has a durable intent that names it.
WriteAhead ==
  backups > 0 => intent

\* Soft-fail safety: after rollback, workspace matches caller and nothing exposed.
SoftFailSafe ==
  phase = "RolledBack" => (workspace = caller /\ exposed = FALSE /\ backups = 0)

\* Exposure only after full apply, with every backup removed and the intent cleared.
ExposeSafe ==
  exposed => (phase = "Done" /\ applied = Outputs /\ backups = 0 /\ intent = FALSE
              /\ \A o \in Outputs : workspace[o] = "cached")

\* Hard kill may mix; must not expose.
KillNotExpose ==
  phase = "Killed" => exposed = FALSE

====
