# Edit Passport plan: JSON bundle + replica viewer + IPTC source type + signed C2PA at seal time (package 3)

Date 2026-11-27. Binding: decisions.md Q8, Q12, Q13, Q14, Q15; novelty-plan #2; scope conflict 5 and 5a item 6 (17(B)).
Reads: seal-plan.md (record shape, hook), guardrails-plan.md (verdict shapes). Out of scope: chain-head signing, generative ops, video.

## Goal
1. After an approved seal, `studio.passport.build(root, record)` writes `runs/passport/<task_id>/`: asset copy, C2PA-signed asset,
   replica viewer copy, steps, verdicts, seal record, AI disclosure block (Q12: passport marking only, no visible label).
2. The signed asset carries one C2PA manifest: `c2pa.opened` on the original photo (ingredient, `c2pa.ingredient.v3`),
   one `c2pa.edited` / `c2pa.cropped` per replica step, IPTC digitalSourceType, and the owner approval assertion.
3. `studio passport-keys` creates the dev signing credential in `~/.brand-studio/keys/` (dir 0700, files 0600). Host-side only.
4. `studio passport T-012 [--rebuild]` rebuilds a bundle for an approved task (seal hook failures are recoverable).

## Verified facts (c2pa-python 0.39.0 installed into .venv 2026-11-27 and probed in the scratchpad, not guessed)
1. API: `c2pa.Builder(manifest: dict, context=None)`, `.add_ingredient(json: dict, format: str, stream)`,
   `.sign(signer, format, src_stream, dst_stream) -> bytes`; `c2pa.Signer.from_info(c2pa.C2paSignerInfo(b"es256", chain_pem, key_pem, None))`;
   `c2pa.Reader(path).get_active_manifest() / get_validation_state() / get_validation_results()`; `c2pa.Context.from_dict(cfg)`.
2. **A plain self-signed leaf is rejected** at sign time: `C2paError.Signature: the certificate is invalid` (with or without EKU).
   A leaf signed by a separate CA works. Leaf profile: EC P-256, BasicConstraints ca=False (critical),
   KeyUsage digitalSignature (critical), ExtendedKeyUsage emailProtection, SKI + AKI. CA: ca=True pathlen 0, keyCertSign + cRLSign.
   Chain PEM = leaf then CA (the leaf alone also signs; we ship leaf + CA).
3. Reader result for that chain: `get_validation_state() == "Valid"`, with `activeManifest.failure[0].code == "signingCredential.untrusted"`
   (expected per Q14), and `claimSignature.validated` in success.
4. Ingredient `"label": "original"` + action `parameters.ingredientIds: ["original"]`: the SDK rewrites it to a hashed link to `c2pa.ingredient.v3`.
   Custom assertion label `org.brand-studio.approval` round-trips. PNG and JPEG are supported formats.
5. By default the SDK embeds a thumbnail of the ingredient (the uncropped original). `Context.from_dict({"builder": {"thumbnail":
   {"enabled": false}}})` removes both thumbnails (verified). We turn it off so cropped-out people do not ride along (consent).
6. `cryptography` 50.0.2 is installed, and c2pa-python requires it, so the pin brings it in CI. Key generation uses it; no openssl CLI.
   No TSA (`ta_url=None`, offline); OCSP is skipped (informational code).

## File ownership (no file is in two slices)
| Builder | May edit | May create |
|---|---|---|
| A: keys | `requirements-dev.txt` (add `c2pa-python==0.39.0`), `studio/constants.py` (pkg 3 block, after pkg 2 builder A merges) | `studio/passport_keys.py`, `tests/test_passport_keys.py` |
| B: manifest + sign | none | `studio/c2pa_sign.py`, `tests/test_c2pa_sign.py` |
| C: bundle + CLI | none | `studio/passport.py`, `tests/test_passport.py` |
Order: A first (constants + key loader). B and C code against the signatures below in parallel; C's tests run after B merges.
Outside pkg 3: `studio/__main__.py` belongs to pkg 2 builder A (hook 1). Nobody in pkg 3 edits seal.py, registry.py, sandbox.py or replica/.

## Interfaces

### studio/constants.py (builder A appends)
```python
PASSPORT_REL = RUNS_REL / "passport"                      # runs/passport/<task_id>/
KEYS_DIR_PARTS = (".brand-studio", "keys")                # under Path.home(), resolved at call time (tests set HOME)
KEY_FILE, CHAIN_FILE = "signer.key", "chain.pem"          # PKCS8 EC P-256 key; leaf PEM + CA PEM
KEYS_DIR_MODE, KEY_FILE_MODE = 0o700, 0o600
CERT_DAYS = 365
C2PA_ALG = b"es256"
C2PA_SETTINGS = {"builder": {"thumbnail": {"enabled": False}}}
C2PA_CLAIM_GENERATOR = {"name": "brand-studio", "version": "0.3"}
APPROVAL_LABEL = "org.brand-studio.approval"
STEP_LABEL = "org.brand-studio.step"                      # key inside action parameters
IPTC = "http://cv.iptc.org/newscodes/digitalsourcetype/"
SOURCE_CAPTURE = IPTC + "digitalCapture"
GENERATIVE_SOURCE = {"gen.create": IPTC + "trainedAlgorithmicMedia",           # placeholder: no gen op exists yet
                     "gen.fill": IPTC + "compositeWithTrainedAlgorithmicMedia"}
C2PA_ACTION = {"crop": "c2pa.cropped"}                    # every other replica OP_RANGES op -> "c2pa.edited"
```

### studio/passport_keys.py (builder A, < 150 lines)
```python
class KeysRefused(ValueError): """Owner-facing reason; never holds key bytes."""
@dataclass(frozen=True)
class SigningKeys:
    key_pem: bytes; chain_pem: bytes; fingerprint: str      # "sha256:<hex of leaf DER>"
def keys_dir() -> Path:                                     # Path.home().joinpath(*KEYS_DIR_PARTS); KeysRefused if inside PROJECT_ROOT
def create(force: bool = False) -> Path:                    # CA + leaf (profile above); the CA key is discarded after signing the leaf
def load() -> SigningKeys:                                  # host-only reader
def main(argv: list[str]) -> int:                           # "passport-keys [--force]"; prints dir + fingerprint (CLI entry)
```
- `create`: mkdir, then chmod 0700 (umask-proof); write files with `os.open(O_WRONLY|O_CREAT|O_EXCL, 0o600)`; refuse if present unless force.
- `load` raises KeysRefused (message names the fix `studio passport-keys`) on: role set (`policy.current_role() is not None`), missing files,
  symlinked dir or file, dir mode & 0o077, file mode & 0o077, owner != `os.getuid()`, leaf expired, key not matching the leaf public key.
- Logging only; never log or return key bytes outside SigningKeys.

### studio/c2pa_sign.py (builder B, < 250 lines)
```python
class SignRefused(ValueError): ...
def action_for(index: int, step: dict) -> dict:             # replica step -> one C2PA action; ValueError on an unknown op (fail closed)
def manifest_for(steps: list[dict], record: dict, title: str, mime: str) -> dict:
def sign(asset: Path, original: Path, steps: list[dict], record: dict, keys: SigningKeys, dest: Path) -> dict:  # returns read_back(dest)
def read_back(path: Path) -> dict:   # {"state": str, "failure": [codes], "success": [codes], "manifest": dict}
```
- Non-gen steps go through `replica.steps.validate_step` first. Action per step:
  `{"action": C2PA_ACTION.get(op, "c2pa.edited"), "softwareAgent": {"name": "brand-studio replica"},
  "parameters": {"description": "<op> <value><unit>", STEP_LABEL: {"index": i, "op", "value", "masked": bool, "agent", "source"}}}`.
  A gen.* op adds `"digitalSourceType": GENERATIVE_SOURCE[op]`. No `reason`, no mask body (unsupported masks hold raw XMP descriptor names).
- Manifest: `{"claim_generator_info": [C2PA_CLAIM_GENERATOR], "title": title, "format": mime, "assertions": [
  {"label": "c2pa.actions.v2", "data": {"actions": [{"action": "c2pa.opened", "digitalSourceType": SOURCE_CAPTURE,
  "parameters": {"ingredientIds": ["original"]}}, *steps]}},
  {"label": APPROVAL_LABEL, "data": {"decision": "approved", "seal_sha", "seal_seq", "task_id", "time", "actor", "asset_sha256", "profile_hash"}}]}`.
- Ingredient: `{"title": "original<ext>", "relationship": "parentOf", "label": "original", "format": mime}` with the original file as the stream.
- Mime from suffix: `.jpg/.jpeg -> image/jpeg`, `.png -> image/png`; anything else SignRefused. Builder takes `Context.from_dict(C2PA_SETTINGS)`.
- Writes `dest` via a temp file in the same dir + `os.replace`; closes Builder, Signer, Reader (`with` or close()).

### studio/passport.py (builder C, < 300 lines): the seal hook
```python
def build(root: Path, record: dict, rebuild: bool = False) -> Path:   # returns runs/passport/<task_id>/
def main(argv: list[str], root: Path | None = None) -> int:         # "passport T-012 [--rebuild]"; root, else STUDIO_ROOT env, else PROJECT_ROOT
```
Checks, in order: `record["decision"] == "approved"`; task_id matches `TASK_ID_RE`; `record["sha"]` equals the chain record for that task in
`seal.records(root)` (a forged dict cannot get a passport); `seal.verify(root) == []` and `tasks/approved/<id>.json["seal"]` equals the record
(an in-place edit or an unlinked self-hashed line is refused; a self-hashed line appended in sequence still passes until chain-head signing, hook 5); asset resolved, `is_relative_to(root)`, regular file, sha256 == `record["asset"]["sha256"]`;
`steps.json` sha256 == `record["replica"]["steps_sha256"]`. The asset is copied into the tmp bundle first and hashed and signed from the copy; steps.json and the ingredient `source.*` are likewise read
from the `replica/` copy (no check-then-use on live files). Build in `runs/passport/.<id>.tmp/` under `flock` on the `runs/passport/` dir fd
(the seal hook and a CLI rebuild cannot clobber each other), then `os.replace`; an existing bundle is refused unless rebuild.
Modes: bundle files 0644, bundle dirs 0755 (set before publish; a bundle is meant to be shared); keys dir 0700, key and chain files 0600 (fchmod on the open fd).
| Case | c2pa block in passport.json |
|---|---|
| `adobe_touched` not exactly `false` (true, missing or null: fail closed) | `{"signed": false, "skipped": "adobe_touched"}`; bundle keeps `replica/` (our Pillow renders + steps) and hashes, but no `asset.*` copy and no C2PA `signed.*` (open question 1) |
| asset kind "text" | `{"signed": false, "skipped": "text asset"}` |
| no replica session, or no `source.*` in it | `{"signed": false, "skipped": "no original ingredient"}` |
| else | `c2pa_sign.sign(...)`; a failure (keys missing, SDK error) raises: the seal stands and returns `passport_error` |

Bundle `runs/passport/T-012/`: `passport.json asset.<ext> signed.<ext> steps.json verdicts.json seal.json replica/`
(replica/ = copy of `runs/replica/<session>/` incl. index.html, steps.js and step images; symlinks refused).
```json
{"version": 1, "task_id": "T-012", "pkg": "spring", "seal": {"seq": 7, "sha": "<64 hex>"},
 "asset": {"kind": "file", "path": "out/spring/T-012.png", "sha256": "<64 hex>", "copy": "asset.png"},
 "original": {"path": "runs/replica/demo/source.jpg", "sha256": "<64 hex>"},
 "steps": {"file": "steps.json", "sha256": "<seal replica.steps_sha256>", "count": 5},
 "digital_source_type": "http://cv.iptc.org/newscodes/digitalsourcetype/digitalCapture",
 "ai_disclosure": {"generative": false, "visible_label": false,
   "edit_agents": [{"agent": "asset-editor", "source": "agent", "steps": 3}, {"agent": "lightroom", "source": "xmp", "steps": 1}],
   "judges": [{"stage": 2, "judge": "claude", "model": "claude-opus-5-5", "same_vendor": true, "samples": 2}],
   "note": "Edits are non-generative tone and crop steps chosen by AI agents and approved by the owner."},
 "profile_hash": "sha256:<64 hex>",
 "c2pa": {"signed": true, "file": "signed.png", "state": "Valid", "failure_codes": ["signingCredential.untrusted"],
          "cert_fingerprint": "sha256:<hex>"},
 "built": "2026-11-27T10:02:12+0000"}
```
- `digital_source_type`: `compositeWithTrainedAlgorithmicMedia` if any step op is in GENERATIVE_SOURCE, else `digitalCapture`.
- `judges` from `record["stage2"]` (guardrails shape); empty when stage2 is null. verdicts.json = `{"stage1", "stage2"}` from the record.

## Named tests (real c2pa, real cryptography, real bwrap; no mocks; plain `import c2pa`, no importorskip, so a missing pin fails)
| Test | Proves |
|---|---|
| tests/test_passport_keys.py::test_create_writes_0700_dir_and_0600_files | HOME=tmp: exact modes, chain holds 2 certs, leaf EKU emailProtection; second create without force refused |
| tests/test_passport_keys.py::test_load_refuses_loose_modes_and_symlinks | parametrized: key 0644, dir 0755, symlinked key: KeysRefused naming the fix |
| tests/test_passport_keys.py::test_load_refused_with_studio_role | STUDIO_ROLE=asset-editor: load() raises; no key bytes in the message |
| tests/test_passport_keys.py::test_keys_dir_inside_repo_refused | HOME under PROJECT_ROOT: create() refuses (keys never in the repo) |
| tests/test_passport_keys.py::test_sandbox_cannot_see_keys | real bwrap studio run: open() of the key by absolute path fails, `os.listdir("/home")` fails, an op given that path is refused; key bytes absent from result and steps.jsonl |
| tests/test_c2pa_sign.py::test_sign_round_trip_untrusted_but_valid | Reader: state "Valid", failure codes == ["signingCredential.untrusted"], claimSignature.validated present |
| tests/test_c2pa_sign.py::test_manifest_actions_follow_replica_steps | demo-like steps -> opened + edited/cropped in step order; opened has digitalCapture + hashed ingredient link; no c2pa.color_adjustments |
| tests/test_c2pa_sign.py::test_approval_assertion_carries_seal_sha | read-back org.brand-studio.approval data.seal_sha == record sha |
| tests/test_c2pa_sign.py::test_no_thumbnail_of_original | read-back manifest and ingredient hold no thumbnail (cropped-out pixels not embedded) |
| tests/test_c2pa_sign.py::test_unknown_op_fails_closed_and_gen_op_labelled | op "blur" raises; a gen.fill step gets compositeWithTrainedAlgorithmicMedia |
| tests/test_c2pa_sign.py::test_step_reason_and_mask_not_in_manifest | an injection string in reason and an unsupported XMP mask: neither text is in the manifest JSON |
| tests/test_passport.py::test_seal_approve_builds_signed_bundle | real `seal.seal()` on a tmp root with a replica session: bundle files, passport.json shape, signed asset reads back |
| tests/test_passport.py::test_adobe_touched_gets_json_only | approved Adobe human task: no asset copy, no signed file, c2pa.skipped "adobe_touched", hashes present |
| tests/test_passport.py::test_forged_record_refused | parametrized: sha not in the chain; 1 asset byte changed; steps.json edited: build raises, no bundle dir |
| tests/test_passport.py::test_missing_keys_keeps_seal_and_rebuild_works | no keys: seal returns passport_error; after create(), `studio passport T-001` builds; a second run without --rebuild refuses |
| tests/test_passport.py::test_replica_symlink_refused_and_no_key_in_bundle | replica dir holds a symlink to /etc/passwd: refused; a good bundle never contains the key PEM bytes |
Fixtures: keys from `passport_keys.create()` under monkeypatched HOME; tiny Pillow JPEG/PNG; tasks written straight into tmp `tasks/passed`.
Proof: each builder runs its own test file; C runs `.venv/bin/python -m pytest tests -q` once after merge. CI installs requirements-dev.txt (ci.yml), so the pin covers it.

## Hooks other packages need
1. Pkg 2 builder A (`studio/__main__.py`): add `"passport": "studio.passport", "passport-keys": "studio.passport_keys"` to PASSTHROUGH
   (forwards `main(a.rest)`) and both names to OWNER_ONLY. Seal already calls `policy.optional("studio.passport").build(root, record)`.
2. Pkg 2 `seal.records(root)`: read by build() to confirm the record is in the chain.
3. Pkg 2 page and cockpit (optional, later): show `passport` / `passport_error` from the seal return value.
4. Future gen.* ops (Brand role): add the op to GENERATIVE_SOURCE; `action_for` labels it; unknown ops fail closed.
5. Seal-plan security note 3 (sign the chain head with this key): later; `passport_keys.load()` is the entry point.

## Security notes
1. **STUDIO_ROLE bypass.** `load()` refuses when a role is set; both CLI commands are OWNER_ONLY (hook 1). Env-based (D4): a pane can unset it,
   but still needs a real sealed record in the chain. No sandbox op signs or builds; `studio/registry.py` gains nothing.
2. **Key exposure in sandbox.** bwrap binds only /usr, /dev, tmpfs /tmp and child.py (`BWRAP_ARGS`); CHILD_ENV has no HOME; registry `_p` refuses
   absolute paths. test_sandbox_cannot_see_keys pins all three. Keys are never under PROJECT_ROOT (refused). Panes run as the owner's OS user, so a
   pane's own shell can read the 0600 key: same gap as the page token (seal-plan note 2); the fix is per-pane OS users.
3. **Path escapes.** task_id regex before any join; asset and original resolved + `is_relative_to(root)`; replica copy refuses symlinks;
   bundle dir name comes only from the validated id; keys dir and files refuse symlinks.
4. **Injection into judge prompts.** Passport sends nothing to any model. Step and seal reasons stay as JSON data in bundle files; reasons and
   mask bodies are kept out of the C2PA manifest, which third-party tools display.
5. **Adobe-touched leaks.** No C2PA, no asset copy, no Adobe output as ingredient (any Photoshop Content Credentials stay unread);
   the passport holds hashes, our protocol steps and verdicts only (17(B)). XMP steps keep agent "lightroom"; no raw descriptors in the manifest.
6. **Privacy.** Ingredient thumbnails off (cropped-out people). But `replica/source.*` in the bundle is the uncropped original, so a shared
   bundle can carry people the crop removed: share `signed.*` alone, or strip `replica/source.*`, when consent is not clear. The manifest names agents and models, never the owner; `actor` is "owner".

## Open questions for the owner (defaults apply until answered)
1. Adobe-touched approved assets: default is passport JSON + hashes only, no signed C2PA and no asset copy. Alternative: sign our steps over the
   Adobe render (risk: our claim sits on Adobe output and may sit next to Photoshop's own credentials; needs a 17(B) / 6.16 reading).
