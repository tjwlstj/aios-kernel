---
name: aios-workspace-recovery
description: "AIOS 연결 드라이브, UNC, 잘못된 cwd, 오류 267, 접근 거부, PowerShell 프로필, Git dubious ownership 경고 또는 재연결 후 worktree 불일치에 사용한다."
---

# AIOS Workspace Recovery

## Diagnose read-only

1. If startup fails with an invalid cwd or error 267, start in a known
   local directory such as `C:\`. Isolate profile failures with a no-profile
   or non-login command. Test the mapped drive, UNC path, intended root
   and parent separately with `Test-Path` and `Resolve-Path`.
2. Distinguish missing path, access denied, invalid cwd, profile error and
   Git trust failure. Record the exact dubious ownership warning locally.
   Verify path and ownership. Avoid changing `safe.directory`, ACLs or
   mappings. Never request, print or store SMB credentials or remote tokens.
3. For an accessible trusted checkout, run the following with `$repo` set
   to the intended root. Confirm worktree, branch and upstream together.
   Treat a missing upstream separately from an inaccessible repository.

   ```powershell
   git --no-optional-locks -C $repo rev-parse --show-toplevel HEAD
   git --no-optional-locks -C $repo status --short --branch
   git --no-optional-locks -C $repo worktree list
   git --no-optional-locks -C $repo log -5 --oneline --decorate
   git --no-optional-locks -C $repo remote
   ```

## Reconcile without losing local work

- Until local state is known avoid edits, switching, pulls or resets. An
  authorized remote read can establish published state only. Leave local
  dirty files, untracked files and unpublished commits explicitly unverified.
  Never substitute a remote edit or another checkout for the user's worktree.
- Once access returns, inspect tracked and untracked changes and their
  ownership. Compare HEAD, upstream, beta and main ancestry. During read-only
  work use existing refs and label possible staleness. Fetch without merging
  only when synchronization is in scope.
- For a requested checkpoint, use `$aios-beta-checkpoint-release` after
  `git diff --check` and relevant validation. Report final branch and
  upstream state.

## Stop conditions

Stop and report the boundary when:

- local state remains unknowable
- reconnecting requires credentials or OS-level authority not provided
- the worktree contains overlapping changes with uncertain ownership
- branch history diverged and fast-forward safety cannot be proven

Report the recovered path layer, verified Git state, remaining uncertainty, and
the safest next action.
