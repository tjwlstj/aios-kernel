---
name: aios-beta-checkpoint-release
description: "사용자가 AIOS 체크포인트, commit, push, beta 게시, main 동기화 또는 배포를 요청할 때 사용한다. 검토·준비와 실제 게시 권한을 구분한다."
---

# AIOS Beta-first Checkpoint and Release

## Establish scope before staging

1. Separate review, local commit, remote beta publication and main promotion.
   Stop at the requested step. Moving main requires explicit permission,
   including a same-turn instruction to promote the verified beta result.
2. Inspect `git status --short --branch`, `git branch -vv`, worktree list,
   recent history and each in-scope tracked or untracked file. Preserve user
   changes. Fetch refs without merging for authorized remote work only.
3. Confirm branch and upstream before writing history. Run `git diff --check`.
   Keep unrelated work out of the index and split logical changes when useful.
   Never force push, reset destructively or create a release merge commit.

## Select verification by risk

### Documentation or project skills only

- validate changed skills with `skill-creator/scripts/quick_validate.py`,
  parse each interface YAML and compare the affected routing examples
- check links, maturity wording, code fences, and generated metadata
- run `git diff --check`

Do not claim kernel/QEMU coverage from a prose-only change.

### Testkit, evidence, marker, state, baseline, or CI changes

- use `$aios-verification-tooling-guardian`
- run host verdict tests and PowerShell selftests
- run affected QEMU profiles, shell, and inventory lanes
- preserve artifacts and exact termination results

### Hosted service, worker or learning changes

- use the hosted or SLM skill and relevant `tools/hosted/tests` cases
- isolate user data and run the affected replay or VM test when in scope

### Native kernel, runtime, public header, ABI, or driver changes

- use `$aios-kernel-change-guardian`
- add `$aios-enum-abi-integrity` or `$aios-driver-bringup-qemu` when triggered
- run compile/static checks, the narrow selftest, and affected QEMU matrix

Record every unrun lane.

## Create the local checkpoint

1. Stage exact paths or reviewed hunks.
2. Review `git diff --cached --stat` and `git diff --cached`.
3. Commit with an imperative message describing one logical outcome.
4. Verify `git status`, commit contents, and parentage.
5. Keep the verified commit SHA as the release identity.

## Publish and verify beta first, only when requested

For a local-only checkpoint report the commit and status here without a
push or branch switch. For authorized publication from a work branch,
review fast-forward safety before integrating into `beta`. Avoid switching
through a dirty worktree or taking another worktree's branch.

1. Push the checkpoint chain to `origin/beta`.
2. Verify local `beta`, `origin/beta`, and the intended release SHA agree.
3. Inspect the remote commit and required GitHub Actions run for that SHA.
4. Require terminal success from each required job on the exact SHA.
5. If CI fails, keep `main` unchanged, preserve failure evidence, fix on
   `beta`, and establish a new release SHA.

## Fast-forward main to the same SHA

Proceed only after beta evidence passes and main authority is present.

1. Fetch remote refs again. Stop if local or remote beta moved.
2. Prove local and remote main are ancestors of the verified beta SHA.
3. In a clean `main` worktree, run `git merge --ff-only <verified-sha>`.
4. Confirm HEAD matches the verified SHA. Push `main` without force.
5. Fetch and verify the final identity.

   ```text
   origin/main == origin/beta == verified release SHA
   ```

Do not cherry-pick, squash, rebase, or create a merge commit between verified
beta and main. Those operations create a different release identity.

## Report the authorized outcome

After publishing, return to the default `beta` branch only if safe in the
current worktree. Confirm local checks, skipped lanes, commit list, verified
SHA, remote and CI results, main outcome, final branch and upstream status.
