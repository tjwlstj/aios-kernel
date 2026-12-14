/-
The approved-identity transition of hosted/linux/aios_room/store.py.
Scope: an initialized, owner-selected room, after OS access and input validation.
`prior` is the SQLite operation lookup against the normalized request digest.
`approve` carries the complete tuple after applying an admissible partial update.
SQLite recovery, UUID generation, file access and model-generated text are outside
this model. No proposition depends on an assumption about a language model.
From this directory, run `lean IdentityGate.lean` with the pinned toolchain.
Each `#guard_msgs` checks the exact axiom report during compilation.
-/
namespace AIOS.Room

structure Identity where
  name : String
  reason : String
  source : String

structure Task where
  text : String
  source : String

structure Projection where
  roomId : String
  personaId : String
  revision : Nat
  identity : Option Identity
  nextTask : Option Task

structure Store where
  publicView : Projection
  privateMemo : String

def project (s : Store) : Projection := s.publicView

inductive IdentityEdit where
  | keep
  | approve (fact : Identity)
  | revoke

def editIdentity (old : Option Identity) : IdentityEdit → Option Identity
  | .keep => old
  | .approve fact => some fact
  | .revoke => none

/-- Other fields carry their post-update values, after the owner API has checked the request. -/
structure OwnerUpdate where
  expected : Nat
  identityEdit : IdentityEdit
  nextTask : Option Task
  privateMemo : String

inductive PriorRequest where
  | fresh
  | sameDigest
  | conflictingDigest

/-- Failure exposes no next state. A matching replay returns the current state. -/
def submit (s : Store) (prior : PriorRequest) (u : OwnerUpdate) : Option Store :=
  match prior with
  | .sameDigest => some s
  | .conflictingDigest => none
  | .fresh =>
    if s.publicView.revision = u.expected then
      some ⟨{ s.publicView with revision := u.expected + 1,
                                identity := editIdentity s.publicView.identity u.identityEdit,
                                nextTask := u.nextTask }, u.privateMemo⟩
    else none

theorem memo_is_private (p : Projection) (left right : String) :
    project ⟨p, left⟩ = project ⟨p, right⟩ := rfl

theorem stale_rejected (s : Store) (u : OwnerUpdate) (h : s.publicView.revision ≠ u.expected) :
    submit s .fresh u = none := if_neg h

theorem conflict_rejected (s : Store) (u : OwnerUpdate) :
    submit s .conflictingDigest u = none := rfl

theorem replay_preserves_current (s : Store) (u : OwnerUpdate) :
    submit s .sameDigest u = some s := rfl

theorem fresh_commit (s t : Store) (u : OwnerUpdate) (ok : submit s .fresh u = some t) :
    t.publicView.roomId = s.publicView.roomId ∧ t.publicView.personaId = s.publicView.personaId ∧
    t.publicView.revision = s.publicView.revision + 1 ∧
    t.publicView.identity = editIdentity s.publicView.identity u.identityEdit := by
  simp only [submit] at ok
  split at ok
  · rename_i matched
    cases ok
    rw [matched]
    exact ⟨rfl, rfl, rfl, rfl⟩
  · cases ok

/-- Once absent, a tuple can appear only if this fresh owner edit supplies that exact tuple. -/
theorem restore_requires_approval (s t : Store) (u : OwnerUpdate) (fact : Identity)
    (gone : s.publicView.identity = none) (ok : submit s .fresh u = some t)
    (restored : t.publicView.identity = some fact) : u.identityEdit = .approve fact := by
  have factEq := (fresh_commit s t u ok).2.2.2
  rw [restored, gone] at factEq
  generalize editEq : u.identityEdit = edit at factEq ⊢
  cases edit with
  | keep => cases factEq
  | revoke => cases factEq
  | approve f =>
    cases factEq
    rfl

theorem revocation_and_replay (s t : Store) (u previous : OwnerUpdate)
    (revokes : u.identityEdit = .revoke) (ok : submit s .fresh u = some t) :
    t.publicView.identity = none ∧ submit t .sameDigest previous = some t := by
  have identity := (fresh_commit s t u ok).2.2.2
  rw [revokes] at identity
  exact ⟨identity, rfl⟩

/-- info: 'AIOS.Room.memo_is_private' does not depend on any axioms -/
#guard_msgs in
#print axioms memo_is_private
/-- info: 'AIOS.Room.stale_rejected' does not depend on any axioms -/
#guard_msgs in
#print axioms stale_rejected
/-- info: 'AIOS.Room.conflict_rejected' does not depend on any axioms -/
#guard_msgs in
#print axioms conflict_rejected
/-- info: 'AIOS.Room.replay_preserves_current' does not depend on any axioms -/
#guard_msgs in
#print axioms replay_preserves_current
/-- info: 'AIOS.Room.fresh_commit' does not depend on any axioms -/
#guard_msgs in
#print axioms fresh_commit
/-- info: 'AIOS.Room.restore_requires_approval' does not depend on any axioms -/
#guard_msgs in
#print axioms restore_requires_approval
/-- info: 'AIOS.Room.revocation_and_replay' does not depend on any axioms -/
#guard_msgs in
#print axioms revocation_and_replay

end AIOS.Room
