# The signing key: custody, rotation, revocation, compromise

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

**Status:** added 2026-11-18 (AER-5994, CERT16). Safety and Compliance
reviews this procedure. Step 1 was done on 2026-11-19 except its last
line: the repository-level copy of the key stays until these workflows are on
`main` and a scheduled run has passed with the Environment. Until it is
deleted, a branch that does not name the Environment can still read the key.

One ed25519 key, in minisign format, signs `manifest.json` and
`advisories.json`. A device trusts a pack because that key signed the catalog
that lists the pack's sha256. Whoever holds the key can make every device
install anything. Everything below follows from that.

This procedure answers one hazard: compromise or loss of the signing key. It
does nothing for a wrong pack that was built and signed honestly. That is
bounded by the publish gate and the signed retraction (`manifest-admin.yml`),
not here.

## Who holds it

| Copy | Where | Who can use it |
|---|---|---|
| Offline original, `keys/minisign.sec` | Bill Mallard's own storage and his offline backup | Bill |
| CI copy, `MINISIGN_SECRET_KEY` | the `signing` Environment of `billmallard/makerplane-data` | the jobs listed below, and only when run from `main` |

No agent, reviewer, or other maintainer holds a copy. The secret is never
printed, committed, or pasted into an issue. One custodian is a single point of
failure: if Bill's copy and its backup are lost, recovery is the same as a
compromise (below), and every device needs a software update before it trusts
anything new. Until then no new data reaches any device, so loss is an
availability hazard (the whole fleet's data goes stale), not only a security
one. A second offline holder is recommended but has not been appointed.

### Who can cause a signature

Holding the key and causing a signature are different sets. The second is the
one that matters, and it is much larger than one person:

- **makerplane-data `main`.** The rulesets on `main` block deletion and
  force-push and require CI to pass. Since 2026-11-19 a third ruleset,
  `signing-code-owner-review`, requires a code-owner review: a pull request
  into `main` that touches `.github/workflows/`, `packtools/signing.py`,
  `pyefis_data/cli.py`, `keys/` or `.github/CODEOWNERS` cannot
  merge until `billmallard` approves it. It requires no other approval, so a
  pull request that touches none of those paths still merges on green CI. The
  one bypass is a repository admin merging through a pull request. A green
  commit that edits a signing workflow no longer reaches the key without a
  human review.
- **pyEfis `dev`.** The signing jobs check out pyEfis at `PYEFIS_REF` (`dev`)
  and run its builders in the same job that holds the key. pyEfis `dev` has
  rulesets for CI only, with no review. A green commit there still reaches the
  key.
- **Repository variables.** `PYEFIS_REPO` and `PYEFIS_REF` come from
  repository variables. Whoever can set them can point the signing job at
  another repository's builders.
- **Who that is.** The only human collaborator on either repository is
  `billmallard`. Since 2026-11-19 the agents push and open pull requests as a
  GitHub App, `aerocommons-agents`. It can write code and pull requests on
  both repositories, but it has no Administration, Environments, Secrets or
  Variables permission, so it cannot change a ruleset, the `signing`
  environment or a repository variable, and it is not a bypass actor. Before
  that, the agents pushed with an admin token on Bill's account, which could
  do all three. That token still exists on the agents' host, hidden from their
  runs but not yet removed or narrowed.

Of the three changes that would close most of this, one is in place: the
code-owner review on makerplane-data `main`. Two remain, and both are Bill's
call: pinning the signing job's pyEfis checkout to a reviewed commit, not
`dev`, and moving signing into its own job, apart from the builders, which
closes the pyEfis path properly.

The jobs that read the CI copy are `cyclical.yml` build, `roads.yml` build,
`rivers.yml` build (makerplane-data#16; only with `publish` on, and its
test-build job, which signs with a throwaway key, never reads it),
`water.yml` build, `charts.yml` publish (SECT6, AER-8563; like the others it
checks out pyEfis `dev`, here for the ACC-001 chart reader), `plates.yml`
publish and prune (PLATEPUB1, AER-9383; scheduled like `cyclical.yml`, and it
checks out pyEfis `dev` for the ACC-001 plate reader, which runs in its own
process with the secret withheld), `manifest-admin.yml` admin, and
`advisories.yml` publish.
Each names `environment: signing`, and `tests/test_signing_environment.py`
fails if a job reads the secret without naming it, or if a new signing
workflow appears.

## The keys a device trusts

The device trusts a small set, `PUBLIC_KEYS` in `packtools/signing.py`
(re-exported by `pyefis_data/cli.py`), and accepts a catalog signed by any key
in it. The signature names its key id, so the device picks the key by id. A
signature by a key outside the set is refused, and nothing installs
(`tests/test_key_set.py`). A device that already holds a verified catalog keeps
it, and `pyefis-data status` shows a `CATALOG UNVERIFIED` row; `verify` exits
non-zero (`tests/test_packsig1.py`).

The catalog writers (publish, retract, backfill, the cyclical run, the
advisories feed) read the live catalog against the same set before they edit
it. So the first write signed with next accepts the catalog current signed, and
a catalog signed by any other key is still refused. A writer whose signing
secret is not in the set refuses to start, even on an empty bucket, because
every device would refuse what it signs: a misconfigured `MINISIGN_SECRET_KEY`
stops the run instead of publishing an unusable catalog
(`tests/test_sigkey1.py`). This is why next ships in a device release before
anything signs with it. Only the tests can override the check, to sign with
throwaway keys.

| Slot | Key id | Public key file | State |
|---|---|---|---|
| current | `178caefeabc5afb1` | `keys/minisign.pub` | signs today |
| next | none yet | `keys/minisign-next.pub` (when made) | not generated |

The public key is also copied, for people checking by hand, into
`site/assets/inspect-core.js` (the pack inspector) and `packtools/reportsite.py`
(the verification page). A rotation updates all four places.

## Step 1: put the key in the Environment (once, a repository admin)

An agent's token cannot create Environments (HTTP 403), so this step is
Bill's. The first three commands are safe at any time: a job that does not
name the Environment keeps using the repository secret. Delete the repository
secret only once the workflows that name `signing` are on `main` and a run has
passed. If the Environment does not exist when a job first names it, GitHub
creates one with no branch rule, and the key still comes from the repository
secret.

```bash
R=billmallard/makerplane-data
gh api -X PUT repos/$R/environments/signing --input - <<'EOF'
{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
EOF
gh api -X POST repos/$R/environments/signing/deployment-branch-policies -f name=main -f type=branch
gh secret set MINISIGN_SECRET_KEY --repo $R --env signing < keys/minisign.sec
# After the next scheduled cyclical run on main succeeds with the Environment:
gh secret delete MINISIGN_SECRET_KEY --repo $R
```

Check: `gh api repos/$R/environments/signing/deployment-branch-policies`
lists only `main`; `gh secret list --repo $R` no longer lists the key;
`gh secret list --repo $R --env signing` does.

What it then holds: a run on any other branch that names the Environment is
refused before its first step, and a job that does not name it gets an empty
secret. What it does not hold (the first three are the paths in "Who can
cause a signature" above):

- Anyone who can push to `main` can still change a signing workflow.
- The signing job checks out pyEfis at `PYEFIS_REF` (`dev`) and runs its
  builders in the same job that holds the key. A change on pyEfis `dev` can
  read the key. Splitting signing into its own job is a later change.
- The repository variables that pick the builder source still steer the
  signing job.
- The R2 write credentials are still repository secrets. They cannot sign,
  so a device refuses a catalog they alone can write. They can still delete
  packs or `manifest.json` (every device's data then goes stale), or serve an
  older signed catalog. A device with a cached catalog refuses the older one
  (CERT3). A device with no cache has no baseline and accepts it; the packs'
  currency windows then show expired data, and the DATA flag says so.

A consequence: `water.yml` and `manifest-admin.yml` have been dispatched from
`dev` before. After step 1 they run from `main` only, as do the dry runs of
`advisories.yml` and the states test-runs of `roads.yml`. Try a change to a
signing workflow locally with `packtool`, or on `main` with publishing off.

## Rotation (planned)

1. Bill generates the next pair offline:
   `packtool genkey --out keys-next --comment "makerplane-data signing key (next)"`,
   and backs up its `.sec` as he did the current one.
2. A PR commits `keys/minisign-next.pub`, adds it as the second entry of
   `PUBLIC_KEYS`, and fills in the key id in the table above. Release it.
3. Wait until the devices that matter carry that release. We cannot see device
   versions; the wait is Bill's call.
4. Cut over: `gh secret set MINISIGN_SECRET_KEY --repo $R --env signing < keys-next/minisign.sec`,
   then re-sign (the next cyclical run, or `manifest-admin.yml`). A device
   that has the new release accepts it. One that does not refuses it, keeps
   its last verified catalog, shows `CATALOG UNVERIFIED` on its status screen,
   and its data goes stale. It never installs something it cannot verify.
5. In a later release, next becomes current (`keys/minisign.pub`), the old key
   leaves `PUBLIC_KEYS`, and a new next is generated. Destroy the old `.sec`
   once no device needs the old key.

## Revocation, and the response to a compromise

Revocation is removing a key from `PUBLIC_KEYS` and releasing `pyefis_data`.
It reaches a device only when that device's software is updated. That update
is outside the signed chain, so until it happens the device still trusts the
revoked key.

If the key may be compromised (a leaked log, a suspect workflow run, a lost
backup):

1. **Stop our own signing.** Delete the Environment secret. That stops our
   pipeline publishing with the key; it does not stop whoever else has it.
2. **Switch keys.** If next exists and was not exposed, do rotation step 4
   now. If there is no next, or it was exposed too, generate a new pair and
   release it at once. Every device then needs a software update before it
   trusts anything new.
   Switching keys does not recover a device that has already taken a catalog
   signed by whoever else holds the key. Such a catalog can carry a
   far-future `generated` stamp (2099, say). The device caches it, and every
   legitimate catalog after it is older, so the device refuses each one as a
   rollback (CERT3). It stays on that catalog. Step 2 protects only devices
   that have not yet taken a bad catalog. For any device that has, only step
   3 helps. `--allow-rollback` recovers a device by hand, but only one whose
   owner already knows it is affected.
3. **Revoke.** Release `pyefis_data` with the compromised key removed from
   `PUBLIC_KEYS`, and tell builders to update. Once a device has the release,
   its cached catalog no longer verifies, so it no longer counts as a
   baseline, and a legitimate catalog installs. Do not rely on the advisory
   feed to tell them: it is signed with the same key. Tell them also that,
   until they update, they should not import a bundle (`pyefis-data import`,
   `update --source`) or set a `base_url` that did not come from
   navdata.aerocommons.org.
4. **Close our serving door.** Rotate the R2 credentials
   (`docs/cloudflare_setup.md`). That stops a bad catalog being served from
   our bucket. It does not stop it reaching devices another way: a device
   accepts a validly signed catalog from a USB bundle or from any `base_url`
   set in `data.yaml`, as well as from our bucket.
5. **Find what was signed.** Every pack a workflow here built and published
   has a build provenance attestation (`docs/provenance.md`), signed by
   Sigstore, not by our key; a staged water publish is the one exception. A
   catalog entry whose pack has no attestation from our workflow, or whose
   `build_run_url` is not a run of this repository, is suspect.
6. Write up what happened in the issue, with the exposure window.

The real limit is step 3: a revocation that depends on each device's
software update. Our pipeline's exposure ends at step 1. A device's exposure
ends only when it takes the release in step 3, and we cannot see when that
is. A self-certifying key chain (each new key set signed by the
old one, as The Update Framework's root role does) would let keys rotate and
be revoked through the signed catalog itself. That is a proposal, not built.

## Who built each signed pack

Each catalog entry names, beside its sha256: `build_commit`, the
makerplane-data commit that built it; `build_run_url`, the workflow run that
built and signed it (the run id is the last segment); and `pyefis_commit`, the
pyEfis commit whose tools built it (CERT5a). All three come from the pack's
test record, which the signature binds by `report_sha256`. Entries published
before a field existed leave it empty.
