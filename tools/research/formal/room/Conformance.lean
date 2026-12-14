import IdentityGate
import Lean.Data.Json

open AIOS.Room Lean

namespace Conformance

deriving instance ToJson for AIOS.Room.Identity
deriving instance ToJson for AIOS.Room.Task

def row (label : String) (accepted : Bool) (s : Store) : Json :=
  let p := project s
  let projection := Json.mkObj [("schema_version", toJson 1), ("room_id", toJson p.roomId),
    ("persona_id", toJson p.personaId), ("revision", toJson p.revision),
    ("identity", toJson p.identity), ("next_task", toJson p.nextTask)]
  Json.mkObj [("step", toJson label), ("accepted", toJson accepted), ("projection", projection)]

/-- Record the observable state even for a refusal. -/
def observe (label : String) (s : Store) (prior : PriorRequest) (update : OwnerUpdate) : IO Store := do
  let result := submit s prior update
  let after := result.getD s
  IO.println (row label result.isSome after).compress
  return after

def trace (room persona : String) : IO Unit := do
  let first : Identity := ⟨"Chesi", "watch", "note-1"⟩
  let second : Identity := ⟨"Chesi", "map", "note-2"⟩
  let third : Identity := ⟨"Lumen", "light", "note-3"⟩
  let task : AIOS.Room.Task := ⟨"chart", "task-note"⟩
  let start : Store := ⟨⟨room, persona, 1, some first, some task⟩, "initial memo"⟩
  IO.println (row "initialized" true start).compress
  let memo : OwnerUpdate := ⟨1, .keep, some task, "left memo"⟩
  let kept ← observe "keep-left" start .fresh memo
  let _ ← observe "keep-right" start .fresh { memo with privateMemo := "right memo" }
  let approve : OwnerUpdate := ⟨2, .approve second, some task, "left memo"⟩
  let changed ← observe "approve" kept .fresh approve
  let _ ← observe "stale" changed .fresh approve
  let _ ← observe "conflict" changed .conflictingDigest { approve with identityEdit := .approve third }
  let revoked ← observe "revoke" changed .fresh ⟨3, .revoke, some task, "left memo"⟩
  let _ ← observe "old-update" revoked .sameDigest approve
  let _ ← observe "old-init" revoked .sameDigest ⟨0, .approve first, some task, "initial memo"⟩
  let _ ← observe "restore" revoked .fresh ⟨4, .approve third, some task, "left memo"⟩

end Conformance

def main : List String → IO Unit
  | [room, persona] => Conformance.trace room persona
  | _ => throw (IO.userError "expected room and persona IDs")
