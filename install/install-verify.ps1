# Dodaios — verifying one-liner for Windows (Wave 3 supply-chain).
#
# Usage:
#   irm https://github.com/Dodaios/Dodaios/releases/download/<TAG>/install-verify.ps1 | iex
#
# Wave 3 demands 3-of-3 independent trust axes — all must validate or the
# verifier refuses to hand off to install.ps1:
#
#   Axis A (online, ephemeral): cosign keyless signature against Fulcio,
#                               minted by this repo's GitHub Actions workflow
#                               via OIDC. install.ps1.sig + install.ps1.pem +
#                               install.ps1.bundle (the Wave 1 trio).
#
#   Axis B (offline, long-lived): cosign --key signature against an
#                               Ed25519 public key generated in an
#                               air-gapped ceremony, pinned in this script
#                               AND committed at install/keys/offline-ceremony.pub.
#                               install.ps1.cosign.sig (Wave 2 addition).
#
#   Axis C (build-env, SLSA L3 + in-toto layout): slsa-verifier checks the
#                               SLSA L3 provenance (dodaios.intoto.jsonl,
#                               or personal-jarvis.intoto.jsonl on older tags)
#                               for the installer artifact AND the verifier
#                               cross-checks the in-toto layout's pinned
#                               functionary identity-regexp against the
#                               Fulcio identity in the provenance. This adds
#                               independent attestation of the BUILD ENVIRONMENT
#                               on top of axis A's artifact-only attestation:
#                               an attacker who compromises the runner but
#                               signs the same content is caught because the
#                               BUILD INPUTS (recorded in the provenance) have
#                               changed.
#
#   Axis D (post-quantum, FIPS 204): ML-DSA-65 (CRYSTALS-Dilithium category 3)
#                               key-bound signature using a private key
#                               generated alongside the Wave-2 offline-ceremony
#                               key. Defense in depth against Shor's algorithm
#                               and store-now-decrypt-later. Verified in stage
#                               [13/13] in TRANSITION MODE: if `openssl.exe`
#                               >= 3.5 is on PATH, the PQ signature is
#                               enforced; otherwise it is SKIPPED with an
#                               explicit warning (classical axes A+B+C have
#                               already validated). Never silently skipped.
#
# Any non-zero exit anywhere in stages [0/13]..[13/13] is FAIL-CLOSED: the
# second-stage installer is never executed.
#
# See docs/supply-chain/threat-model.md and install/TRUST_ROOT.md.

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# ------------------------------------------------------------------- pins
$EXPECTED_REPO = "$env:JARVIS_OFFICIAL_REPO_SLUG"
if (-not $EXPECTED_REPO) { $EXPECTED_REPO = 'Dodaios/Dodaios' }
if ($EXPECTED_REPO -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') {
    throw 'JARVIS_OFFICIAL_REPO_SLUG must be an exact owner/repository slug'
}
$EXPECTED_WORKFLOW_PATH   = '.github/workflows/sign-installer.yml'
$EXPECTED_OIDC_ISSUER     = 'https://token.actions.githubusercontent.com'
$COSIGN_VERSION           = 'v2.4.1'
$COSIGN_SHA256_WINDOWS    = '8d57f8a42a981d27290c4227271fa9f0f62ca6630eb4a21d316bd6b01405b87c'

# WAVE 2 PINNED OFFLINE KEY — fingerprint 1e8f2fa590e6454daff34e88e7bde8ffcf04b1eb235f0ca11ff9ebc65e2d1d3a
#
# Ed25519 public key produced in the air-gapped offline-ceremony documented
# in docs/supply-chain/wave2-key-ceremony.md. Fingerprint is sha256(DER(pubkey)).
# Inlined here (not just fetched from the release) so an attacker who controls
# the release-asset store cannot quietly swap the key: stage [3/13] also fetches
# the released copy and refuses to proceed if the two diverge.
$OFFLINE_CEREMONY_PUBKEY_PEM = @'
-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEArlfig3ALFBrED+VrNZ8hlrVnRJxDnI8PCkxGB26N4U4=
-----END PUBLIC KEY-----
'@
$OFFLINE_CEREMONY_PUBKEY_FINGERPRINT = '1e8f2fa590e6454daff34e88e7bde8ffcf04b1eb235f0ca11ff9ebc65e2d1d3a'

# WAVE 4 PINNED POST-QUANTUM KEY - fingerprint
# db0073bf5b77d5b0e4e5547bfcf86227031c9a138cb3088a57c270b8fbac4073
#
# ML-DSA-65 public key (NIST FIPS 204 category 3). Generated alongside the
# Wave-2 offline-ceremony key using OpenSSL 3.5.6's
# `openssl genpkey -algorithm ML-DSA-65`. Fingerprint is sha256(DER(SPKI)).
# Inlined here (not just fetched from the release) so an attacker who
# controls the release-asset store cannot quietly swap the key: stage
# [12/13] also fetches the released copy and refuses to proceed if the
# two diverge - same defense pattern as the Wave-2 offline key.
$PQ_MLDSA65_PUBKEY_PEM = @'
-----BEGIN PUBLIC KEY-----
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
h5pIHhiz
-----END PUBLIC KEY-----
'@
$PQ_MLDSA65_PUBKEY_FINGERPRINT = 'db0073bf5b77d5b0e4e5547bfcf86227031c9a138cb3088a57c270b8fbac4073'
# Released asset name (axis-D pubkey cross-check) - must match the
# workflow's `cp install/keys/pq-mldsa65.pub.pem out/pq-mldsa65.pub.pem`.
$PQ_MLDSA65_PUBKEY_ASSET_NAME = 'pq-mldsa65.pub.pem'
# Suffix the workflow attaches per artifact (e.g. install.ps1.mldsa.sig).
$PQ_MLDSA65_SIG_EXT = '.mldsa.sig'

# WAVE 3 - slsa-verifier release pin. Same SHA-256 trust pattern as cosign:
# we download the slsa-verifier binary for Windows/AMD64 and refuse to
# execute it unless its hash matches the pin. Source of truth for the
# hash:
#   https://github.com/slsa-framework/slsa-verifier/blob/main/SHA256SUM.md
# Pinned version: v2.7.0 — required for compatibility with the
# slsa-github-generator v2.1.0 we use in sign-installer.yml. That
# generator emits provenance bundles with tlog entry type `dsse:0.0.1`,
# which v2.6.0 verifier rejects ("expected intoto:0.0.2, got dsse:0.0.1").
# v2.7.0 accepts BOTH formats and is the version the generator's own
# generate-builder.sh bundles internally (VERIFIER_RELEASE=v2.7.0).
# Bumping this further requires updating TRUST_ROOT.md section 4 with
# verification provenance.
$SLSA_VERIFIER_VERSION        = 'v2.7.0'
$SLSA_VERIFIER_SHA256_WINDOWS = '61ff8b1cca6ac0012b0ba906367836f64a389444766be437df2a69f71285f43b'

# Expected source URI passed to `slsa-verifier verify-artifact --source-uri`.
# Must match the repo whose Actions identity built+attested the release.
$EXPECTED_SLSA_SOURCE_URI = "github.com/$EXPECTED_REPO"

# Expected Fulcio identity_regexp inside install/in-toto/layout-content-anchor.json.
# Wave-5 audit Finding 3: the layout doc is UNSIGNED - a content-anchor only.
# The constant below is the actual source of truth, baked into this signed
# verifier. Drift means either the layout was modified or the pin is stale -
# both are fail-closed.
$ExpectedRepoRegex = [regex]::Escape($EXPECTED_REPO)
$EXPECTED_INTOTO_IDENTITY_REGEXP = "^https://github\.com/$ExpectedRepoRegex/\.github/workflows/sign-installer\.yml@refs/tags/v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9._-]+)?$"

# Filename of the SLSA L3 provenance attestation. The release uploads
# this file under exactly this name; SA-2 owns the workflow contract.
$SLSA_PROVENANCE_FILENAME        = 'dodaios.intoto.jsonl'
$LEGACY_SLSA_PROVENANCE_FILENAME = 'personal-jarvis.intoto.jsonl'

# Filename of the content-anchor layout assertion uploaded to the release.
# Wave-5 audit Finding 3 renamed this from `layout.template.json` to
# `layout-content-anchor.json` to remove the implicit "in-toto signed
# layout" overclaim - the document is in-toto-shaped but UNSIGNED;
# authenticity comes from this signed verifier byte-comparing the
# constant against the asserted identity_regexp.
$INTOTO_LAYOUT_FILENAME = 'layout-content-anchor.json'

# -- helper: SHA-256 fingerprint of a PEM-encoded SubjectPublicKeyInfo DER.
# We deliberately avoid relying on a local openssl.exe (not always present
# on Windows boxes); instead we strip the PEM armor, base64-decode the body,
# and SHA-256 the resulting DER. That is exactly what
# `openssl pkey -pubin -outform DER | openssl dgst -sha256` computes.
function Get-PubkeyFingerprint([string]$PemText) {
    $lines = $PemText -split "`r?`n" | Where-Object {
        $_ -and ($_ -notmatch '^-----')
    }
    $b64 = ($lines -join '').Trim()
    if (-not $b64) { return $null }
    try {
        $der = [Convert]::FromBase64String($b64)
    } catch {
        return $null
    }
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $hash = $sha.ComputeHash($der)
    } finally {
        $sha.Dispose()
    }
    return ([System.BitConverter]::ToString($hash) -replace '-', '').ToLower()
}

# The installer look (install.ps1, dodaios/setup/install_ui.py): a gold pill
# per stage, a check per passed check, a red rail under a failure. The same
# rules decide what the console can show: no colour with NO_COLOR, TERM=dumb,
# without virtual-terminal output or when output is redirected (FORCE_COLOR
# turns it back on); plain ASCII with DODAIOS_INSTALL_ASCII. Presentation
# only: no check below depends on any of it. The source stays ASCII (this
# file is served BOM-less and read as cp1252): glyphs come from code points.
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
# The whole run is timed from here; install.ps1 and installer.py carry the
# start on and show the total on the finale card.
if (-not $env:JARVIS_INSTALL_STARTED_AT) {
    $env:JARVIS_INSTALL_STARTED_AT = [string][DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
}
$VRedirected = $true
try { $VRedirected = [Console]::IsOutputRedirected } catch { $VRedirected = $true }
$VVt = $false
try { $VVt = [bool]$Host.UI.SupportsVirtualTerminal } catch { $VVt = $false }
$VColor = (-not $env:NO_COLOR) -and ("$env:TERM" -ne 'dumb') -and
    ((-not $VRedirected -and $VVt) -or ($VRedirected -and $env:FORCE_COLOR))
$VAscii = @("$env:DODAIOS_INSTALL_ASCII", "$env:JARVIS_INSTALL_ASCII") |
    Where-Object { $_ -and $_ -notin @('0', 'false', 'no', 'off') }
$VEsc = [char]27
if ($VColor) {
    $VBold = "$VEsc[1m"; $VRst = "$VEsc[0m"; $VOk = "$VEsc[38;2;34;195;94m"; $VWarn = "$VEsc[38;2;245;158;11m"
    $VBad = "$VEsc[38;2;223;58;58m"; $VMuted = "$VEsc[38;2;138;138;138m"
    $VPill = "$VEsc[1;38;2;10;10;10;48;2;255;214;10m"
} else {
    $VBold = ''; $VRst = ''; $VOk = ''; $VWarn = ''; $VBad = ''; $VMuted = ''; $VPill = ''
}
if ($VAscii) {
    $VOkG = '+'; $VFailG = 'x'; $VRail = '|'; $VDot = '-'
} else {
    $VOkG = if ($env:WT_SESSION) { [string][char]0x2713 } else { [string][char]0x221A }
    $VFailG = [string][char]0x00D7; $VRail = [string][char]0x2503; $VDot = [string][char]0x00B7
}
$script:VInFail = $false
function Write-VerifyStage([string]$Tag, [string]$Text) {
    $script:VInFail = $false
    Write-Host ''
    if ($VColor) { Write-Host "  $VPill $Tag $VRst  $VBold$Text$VRst" } else { Write-Host "  [$Tag] $Text" }
}
function Write-VerifyOk([string]$Text) {
    $script:VInFail = $false
    Write-VerifyLog "     $VOk$VOkG$VRst  $($Text.Trim())"
}
function Write-VerifyWarn([string]$Text) {
    $script:VInFail = $false
    Write-VerifyLog "     $VWarn$VBold!$VRst  $($Text.Trim())"
}
# The first line of a failure gets the mark, the lines after it the red rail;
# a transition-mode WARNING is drawn as one.
function Write-VerifyErr([string]$Text) {
    $line = $Text.Trim()
    if ($line -like 'WARNING:*') { Write-VerifyWarn $line; return }
    if (-not $script:VInFail) {
        $script:VInFail = $true
        Write-VerifyLog "     $VBad$VBold$VFailG$VRst  $VBold$line$VRst"
    } else {
        Write-VerifyLog "     $VBad$VRail$VRst  $line"
    }
}
function Write-VerifyLog([string]$Text) {
    $script:VInFail = $false
    if ($Text.Trim()) { Write-Host "        $($Text.Trim())" }
}
# Leaving a signature out of a release must not be a way around axis D.
function Assert-PqSignatureWaived([string]$Name) {
    Write-VerifyErr "  $Name.mldsa.sig not present in release $Tag."
    if ($env:JARVIS_INSTALL_ALLOW_NO_PQ -ne '1') {
        Write-VerifyErr '  refusing - axis D requires <artifact>.mldsa.sig per release.'
        Write-VerifyErr '  if this is a legacy (pre-Wave-5.1) tag, set $env:JARVIS_INSTALL_ALLOW_NO_PQ=1 to bypass.'
        exit 1
    }
    Write-VerifyErr '  proceeding under $env:JARVIS_INSTALL_ALLOW_NO_PQ=1 (override acknowledged).'
}

Write-Host ''
if ($VColor) {
    Write-Host "  $VPill DODAIOS $VRst  $($VBold)Verified installer $VDot Windows$VRst"
} else {
    Write-Host "  DODAIOS  Verified installer $VDot Windows"
}
Write-Host "  $($VMuted)Every signature is checked before anything runs: Sigstore, an offline key,$VRst"
Write-Host "  $($VMuted)SLSA L3 build provenance and ML-DSA-65. Any failed check stops here.$VRst"

# ------------------------------------------------------------------- tag
Write-VerifyStage '0/13' 'Resolving release tag'
$Tag = $env:JARVIS_INSTALL_TAG
if (-not $Tag) {
    Write-VerifyLog '      JARVIS_INSTALL_TAG not set - resolving latest release...'
    # 'latest' redirects to /tag/<vX.Y.Z>; we capture the redirect.
    try {
        $resp = Invoke-WebRequest -Uri "https://github.com/$EXPECTED_REPO/releases/latest" -MaximumRedirection 0 -ErrorAction SilentlyContinue
    } catch {
        # On redirect, .NET throws; the Location header is inside $_.Exception.Response.Headers.
        $resp = $_.Exception.Response
    }
    if ($resp -and $resp.Headers.Location) {
        $Tag = ($resp.Headers.Location -split '/tag/')[-1]
    } elseif ($resp -and $resp.Headers['Location']) {
        $Tag = ($resp.Headers['Location'] -split '/tag/')[-1]
    }
    if (-not $Tag) {
        Write-VerifyErr '  failed to resolve latest release tag - set $env:JARVIS_INSTALL_TAG explicitly.'
        exit 1
    }
}
Write-VerifyOk "      Tag pinned: $Tag"
# ------------------------------------------------------------------- staging
$Staging = Join-Path $env:TEMP ("jarvis-install-verify-" + [System.IO.Path]::GetRandomFileName())
New-Item -ItemType Directory -Path $Staging | Out-Null
Write-VerifyLog "      Staging: $Staging"
try {
    # --------------------------------------------------------------- platform
    Write-VerifyStage '1/13' 'Detecting platform'
    # --- verifier-architecture begin
    # Windows 11 on Arm runs unmodified x64 user-mode applications through its
    # built-in emulation. ARM64 therefore uses the exact same SHA-pinned x64
    # verifier binaries as AMD64; no alternate download or trust pin is
    # accepted. Every other architecture remains fail-closed.
    $arch = ([string]$env:PROCESSOR_ARCHITECTURE).Trim().ToUpperInvariant()
    $supportedArchitectures = @('AMD64', 'ARM64')
    if ($arch -notin $supportedArchitectures) {
        $reportedArch = if ($arch) { $arch } else { '<unknown>' }
        Write-Host "  unsupported platform: Windows/$reportedArch (expected AMD64 or ARM64)" -ForegroundColor Red
        exit 1
    }
    if ($arch -eq 'ARM64') {
        Write-Host '      Platform: Windows/ARM64 -> SHA-pinned cosign-windows-amd64.exe + slsa-verifier-windows-amd64.exe via built-in Windows 11 x64 emulation' -ForegroundColor Green
    } else {
        Write-Host '      Platform: Windows/AMD64 -> SHA-pinned cosign-windows-amd64.exe + slsa-verifier-windows-amd64.exe' -ForegroundColor Green
    }
    # --- verifier-architecture end

    # --------------------------------------------------------------- cosign
    Write-VerifyStage "2/13" "Bootstrapping cosign $COSIGN_VERSION (SHA-256 pinned)"
    $CosignBin = Join-Path $Staging 'cosign.exe'
    $CosignUrl = "https://github.com/sigstore/cosign/releases/download/$COSIGN_VERSION/cosign-windows-amd64.exe"
    Invoke-WebRequest -Uri $CosignUrl -OutFile $CosignBin -UseBasicParsing | Out-Null

    $ActualSha = (Get-FileHash -Path $CosignBin -Algorithm SHA256).Hash.ToLower()
    if ($ActualSha -ne $COSIGN_SHA256_WINDOWS) {
        Write-VerifyErr '  cosign SHA-256 mismatch!'
        Write-VerifyErr "    expected: $COSIGN_SHA256_WINDOWS"
        Write-VerifyErr "    actual:   $ActualSha"
        Write-VerifyErr '  abort - the downloaded cosign is NOT the version this verifier was rooted against.'
        exit 1
    }
    Write-VerifyOk "      cosign SHA-256 OK ($COSIGN_SHA256_WINDOWS)"
    # --------------------------------------------------------------- artifact + signatures
    Write-VerifyStage "3/13" "Fetching install.ps1 + Fulcio trio + offline-ceremony signature from release $Tag"
    $RelBase = "https://github.com/$EXPECTED_REPO/releases/download/$Tag"
    foreach ($filename in 'install.ps1','install.ps1.sig','install.ps1.pem','install.ps1.bundle','install.ps1.cosign.sig') {
        Invoke-WebRequest -Uri "$RelBase/$filename" -OutFile (Join-Path $Staging $filename) -UseBasicParsing | Out-Null
    }
    $Artifact  = Join-Path $Staging 'install.ps1'
    $Sig       = Join-Path $Staging 'install.ps1.sig'
    $Pem       = Join-Path $Staging 'install.ps1.pem'
    $Bundle    = Join-Path $Staging 'install.ps1.bundle'
    $CosignSig = Join-Path $Staging 'install.ps1.cosign.sig'

    # Write the inlined pubkey to disk; cosign --key wants a file path.
    $InlinedPubkey  = Join-Path $Staging 'offline-ceremony.pub.inlined'
    $ReleasedPubkey = Join-Path $Staging 'offline-ceremony.pub.released'
    Set-Content -Path $InlinedPubkey -Value $OFFLINE_CEREMONY_PUBKEY_PEM -Encoding ascii -NoNewline

    # Fetch the released copy of the offline-ceremony public key and assert
    # it matches the inlined one by SHA-256 of the DER-form SPKI. FIRST tamper
    # detection - catches a swapped published .pub BEFORE any signature math.
    try {
        Invoke-WebRequest -Uri "$RelBase/offline-ceremony.pub" -OutFile $ReleasedPubkey -UseBasicParsing | Out-Null
    } catch {
        Write-VerifyErr "  failed to fetch $RelBase/offline-ceremony.pub"
        Write-VerifyErr '  the release MUST publish the offline-ceremony public key as a cross-check asset.'
        exit 1
    }

    $InlinedFp  = Get-PubkeyFingerprint $OFFLINE_CEREMONY_PUBKEY_PEM
    $ReleasedFp = Get-PubkeyFingerprint (Get-Content -Raw -Path $ReleasedPubkey)

    if (-not $InlinedFp -or -not $ReleasedFp) {
        Write-VerifyErr '  could not compute fingerprint of inlined or released offline-ceremony.pub'
        Write-VerifyErr "  inlined:  $InlinedFp"
        Write-VerifyErr "  released: $ReleasedFp"
        exit 1
    }
    if ($InlinedFp -ne $OFFLINE_CEREMONY_PUBKEY_FINGERPRINT) {
        Write-VerifyErr '  inlined offline-ceremony pubkey fingerprint mismatch!'
        Write-VerifyErr "    expected (pinned in verifier): $OFFLINE_CEREMONY_PUBKEY_FINGERPRINT"
        Write-VerifyErr "    actual   (heredoc):            $InlinedFp"
        Write-VerifyErr '  this script has been tampered with - refusing.'
        exit 1
    }
    if ($ReleasedFp -ne $OFFLINE_CEREMONY_PUBKEY_FINGERPRINT) {
        Write-VerifyErr '  released offline-ceremony pubkey fingerprint mismatch!'
        Write-VerifyErr "    expected (pinned in verifier): $OFFLINE_CEREMONY_PUBKEY_FINGERPRINT"
        Write-VerifyErr "    actual   (release asset):      $ReleasedFp"
        Write-VerifyErr '  the published offline-ceremony.pub does NOT match the verifier pin - refusing.'
        exit 1
    }
    Write-VerifyOk '      install.ps1 + .sig + .pem + .bundle + .cosign.sig downloaded'
    Write-VerifyOk "      offline-ceremony pubkey fingerprint OK ($OFFLINE_CEREMONY_PUBKEY_FINGERPRINT)"
    # --------------------------------------------------------------- verify Fulcio (axis A)
    Write-VerifyStage '4/13' 'Verifying Fulcio keyless signature (axis A - GitHub Actions OIDC)'
    $IdentityRegex = "^https://github.com/$EXPECTED_REPO/$([regex]::Escape($EXPECTED_WORKFLOW_PATH))@refs/tags/v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9._-]+)?`$"

    # AXIS-A INVOCATION: cosign verify-blob (Fulcio keyless, with bundle + tlog)
    & $CosignBin verify-blob `
        --certificate                  $Pem `
        --signature                    $Sig `
        --bundle                       $Bundle `
        --certificate-identity-regexp  $IdentityRegex `
        --certificate-oidc-issuer      $EXPECTED_OIDC_ISSUER `
        --insecure-ignore-tlog=false `
        $Artifact
    if ($LASTEXITCODE -ne 0) {
        Write-VerifyErr '  axis A: cosign verification FAILED.'
        Write-VerifyErr "  the downloaded install.ps1 is NOT signed by $EXPECTED_REPO's release workflow."
        Write-VerifyErr '  refusing to execute.'
        exit 1
    }
    Write-VerifyOk "      axis A OK (identity=$EXPECTED_REPO / $EXPECTED_WORKFLOW_PATH, issuer=$EXPECTED_OIDC_ISSUER)"
    # --------------------------------------------------------------- verify offline ceremony (axis B)
    Write-VerifyStage '5/13' 'Verifying offline-ceremony signature (axis B - Ed25519, air-gapped)'
    # cosign verification in --key mode does NOT consult Rekor: this is a pure
    # detached-signature check against the pinned Ed25519 pubkey. Rekor
    # inclusion is enforced once, via axis A's bundle.
    # AXIS-B INVOCATION: cosign verify-blob (offline ceremony, --key Ed25519, no tlog)
    # --insecure-ignore-tlog is intentional here: key-based cosign signatures
    # are NOT uploaded to Rekor (no Fulcio cert to bind them to). Without
    # this flag, cosign tries to look the signature up in Rekor and Rekor
    # rejects with "unsupported hash algorithm: SHA-256 not in [SHA-512]"
    # because Ed25519 mandates SHA-512 internally (RFC 8032).
    & $CosignBin verify-blob `
        --key       $InlinedPubkey `
        --signature $CosignSig `
        --insecure-ignore-tlog `
        $Artifact
    if ($LASTEXITCODE -ne 0) {
        Write-VerifyErr '  axis B: offline-ceremony signature check FAILED.'
        Write-VerifyErr '  install.ps1.cosign.sig does NOT validate against the pinned Ed25519 pubkey'
        Write-VerifyErr "  (fingerprint $OFFLINE_CEREMONY_PUBKEY_FINGERPRINT)."
        Write-VerifyErr '  refusing to execute - Wave 3 demands ALL THREE axes to pass.'
        exit 1
    }
    Write-VerifyOk "      axis B OK (Ed25519, key fingerprint=$OFFLINE_CEREMONY_PUBKEY_FINGERPRINT)"
    # --------------------------------------------------------------- rekor proof
    Write-VerifyStage "6/13" "Checking the Rekor inclusion proof"
    # The proof must be present and its integrated time must not lie in the
    # future. There is deliberately NO maximum age: release bundles are signed
    # once, at tag time, so an age limit made every release unverifiable a day
    # after it was cut (issue #1181). Replay of an older release's genuine
    # bytes is rejected at stage [7/13] by the tag-binding check and by the
    # payload-commit pin (TRUST_ROOT.md section 1 and 10.2).
    $BundleJson = Get-Content -Raw -Path $Bundle | ConvertFrom-Json
    $IntegratedTime = $null
    if ($BundleJson.verificationMaterial -and $BundleJson.verificationMaterial.tlogEntries -and $BundleJson.verificationMaterial.tlogEntries[0].integratedTime) {
        $IntegratedTime = [int64]$BundleJson.verificationMaterial.tlogEntries[0].integratedTime
    } elseif ($BundleJson.rekorBundle -and $BundleJson.rekorBundle.Payload -and $BundleJson.rekorBundle.Payload.integratedTime) {
        $IntegratedTime = [int64]$BundleJson.rekorBundle.Payload.integratedTime
    }
    if (-not $IntegratedTime) {
        Write-VerifyErr '  could not parse Rekor integrated time from bundle - refusing.'
        exit 1
    }
    $Now = [int64]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
    $Age = $Now - $IntegratedTime
    if ($Age -lt 0) {
        Write-VerifyErr "  Rekor integrated time is in the FUTURE (now=$Now, integrated=$IntegratedTime) - refusing."
        exit 1
    }
    Write-VerifyOk "      Rekor inclusion proof present, integrated ${Age}s ago"
    # --------------------------------------------------------------- identity cross-check
    Write-VerifyStage '7/13' 'Cross-checking identity assertions on both axes'
    # Axis A: re-extract SAN from the Fulcio cert and assert it matches the
    # pinned identity regex. cosign already checks this, but we re-assert
    # for paranoia (defence against future cosign behaviour drift).
    # cosign uploads the Fulcio cert as a single-line base64 blob (the raw
    # PEM is base64-wrapped again on disk). X509Certificate2 reads raw PEM
    # but not base64-of-PEM. Detect and decode if needed.
    $PemForLoad = $Pem
    $PemHead = (Get-Content -Path $Pem -TotalCount 1) -as [string]
    if ($PemHead -and -not $PemHead.StartsWith('-----BEGIN')) {
        try {
            $PemForLoad = Join-Path $Staging 'install.ps1.pem.decoded'
            $b64 = (Get-Content -Raw -Path $Pem).Trim()
            [IO.File]::WriteAllBytes($PemForLoad, [Convert]::FromBase64String($b64))
        } catch {
            Write-VerifyErr '  Fulcio cert is neither raw PEM nor base64-of-PEM - refusing.'
            exit 1
        }
    }
    $CertObj = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $PemForLoad
    $SanExt  = $CertObj.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.17' } | Select-Object -First 1
    if (-not $SanExt) {
        Write-VerifyErr '  could not extract SAN extension from Fulcio cert - refusing.'
        exit 1
    }
    $SanText = $SanExt.Format($true)
    # Format($true) emits one entry per line, prefixed e.g. "URL=https://..."
    # or "URI=...". We accept either.
    $CertSan = $null
    foreach ($line in ($SanText -split "`r?`n")) {
        if ($line -match '^(?:URI|URL)\s*=\s*(.+?)\s*$') {
            $CertSan = $matches[1]
            break
        }
    }
    if (-not $CertSan) {
        Write-VerifyErr '  could not parse URI from SAN - refusing.'
        Write-VerifyErr "    raw SAN: $SanText"
        exit 1
    }
    if ($CertSan -cnotmatch $IdentityRegex) {
        Write-VerifyErr '  axis A SAN cross-check FAILED.'
        Write-VerifyErr "    SAN:    $CertSan"
        Write-VerifyErr "    regex:  $IdentityRegex"
        Write-VerifyErr '  refusing to execute.'
        exit 1
    }

    # WAVE 5 TAG-BINDING - Wave-5 audit Finding 1 (downgrade-replay defense).
    #
    # The Fulcio cert SAN carries the exact tag the workflow ran against (e.g.
    # ".../sign-installer.yml@refs/tags/v0.5.1-supplychain-wave5"). The
    # $IdentityRegex above only checks that SOME semver-ish tag is present in
    # the SAN - not that the SAN tag matches the tag the operator asked us to
    # install. Without this cross-check, an attacker who serves the (valid-
    # signed) install.ps1 from a PRIOR release under a fresh URL would pass
    # axes A+B+C+D. (A former 24 h Rekor age limit was dropped in #1181;
    # this check is the replay barrier.)
    #
    # The defense: extract the @refs/tags/<X> suffix from the SAN, compare
    # BYTE-FOR-BYTE against the resolved $Tag. Drift => fail-closed.
    if ($CertSan -match '@refs/tags/(.+)$') {
        $SanTag = $matches[1]
    } else {
        Write-VerifyErr '  axis A: could not extract @refs/tags/<tag> suffix from SAN - refusing.'
        Write-VerifyErr "    SAN: $CertSan"
        exit 1
    }
    if ($SanTag -cne $Tag) {
        Write-VerifyErr "  axis A: SAN tag $SanTag does not match requested tag $Tag - refusing (possible downgrade replay)."
        Write-VerifyErr "    SAN:           $CertSan"
        Write-VerifyErr "    SAN tag:       $SanTag"
        Write-VerifyErr "    requested tag: $Tag"
        Write-VerifyErr '  this defends against an attacker serving valid-signed bytes from a'
        Write-VerifyErr '  different release at a fresh URL - see TRUST_ROOT.md axis E.'
        exit 1
    }
    Write-VerifyOk "      axis A tag-binding OK (SAN tag = requested tag = $Tag)"
    # Axis B: re-assert the inlined-pubkey fingerprint against the on-disk
    # file cosign actually consumed in [5/13]. Defence against race-condition
    # swaps of $InlinedPubkey between stages.
    $FinalFp = Get-PubkeyFingerprint (Get-Content -Raw -Path $InlinedPubkey)
    if ($FinalFp -ne $OFFLINE_CEREMONY_PUBKEY_FINGERPRINT) {
        Write-VerifyErr '  axis B fingerprint drifted between stages!'
        Write-VerifyErr "    pinned:       $OFFLINE_CEREMONY_PUBKEY_FINGERPRINT"
        Write-VerifyErr "    on-disk now:  $FinalFp"
        Write-VerifyErr '  refusing.'
        exit 1
    }
    Write-VerifyOk "      axis A SAN matches pinned regex: $CertSan"
    Write-VerifyOk "      axis B key fingerprint stable:    $FinalFp"
    # --------------------------------------------------------------- bootstrap slsa-verifier
    Write-VerifyStage "8/13" "Bootstrapping slsa-verifier $SLSA_VERIFIER_VERSION (SHA-256 pinned)"
    # Same trust pattern as cosign in [2/13]: SHA-256-pinned binary download.
    # slsa-verifier is the reference implementation that knows how to verify
    # SLSA L3 build provenance against a release. We refuse to execute the
    # downloaded binary unless its hash matches the pin in TRUST_ROOT.md
    # section 4.
    $SlsaVerifierBin = Join-Path $Staging 'slsa-verifier.exe'
    $SlsaVerifierUrl = "https://github.com/slsa-framework/slsa-verifier/releases/download/$SLSA_VERIFIER_VERSION/slsa-verifier-windows-amd64.exe"

    try {
        Invoke-WebRequest -Uri $SlsaVerifierUrl -OutFile $SlsaVerifierBin -UseBasicParsing | Out-Null
    } catch {
        Write-VerifyErr "  failed to download slsa-verifier from $SlsaVerifierUrl"
        exit 1
    }

    $ActualSlsaSha = (Get-FileHash -Path $SlsaVerifierBin -Algorithm SHA256).Hash.ToLower()
    if ($ActualSlsaSha -ne $SLSA_VERIFIER_SHA256_WINDOWS) {
        Write-VerifyErr '  slsa-verifier SHA-256 mismatch!'
        Write-VerifyErr "    expected: $SLSA_VERIFIER_SHA256_WINDOWS"
        Write-VerifyErr "    actual:   $ActualSlsaSha"
        Write-VerifyErr '  abort - the downloaded slsa-verifier is NOT the version this verifier was rooted against.'
        exit 1
    }
    Write-VerifyOk "      slsa-verifier SHA-256 OK ($SLSA_VERIFIER_SHA256_WINDOWS)"
    # --------------------------------------------------------------- SLSA L3 provenance (axis C, part 1)
    Write-VerifyStage '9/13' 'Verifying SLSA L3 build provenance (axis C - independent attestation of build environment)'
    # The workflow uploads a SLSA L3 in-toto provenance attestation alongside
    # the artifacts under the well-known name $SLSA_PROVENANCE_FILENAME. It is
    # generated by the SLSA GitHub generator (slsa-framework/slsa-github-generator)
    # which itself runs in a hardened reusable workflow with a non-falsifiable
    # builder identity - the provenance's "builder.id" cannot be set by the
    # calling repo, so an attacker who poisons sign-installer.yml still cannot
    # emit a provenance that claims a different builder.
    #
    # Axis C catches a class of attacks axis A cannot: an attacker who steals
    # an OIDC token (or the ability to mint Fulcio certs under our identity)
    # can re-sign a tampered binary with the same identity, defeating axis A.
    # But the SLSA provenance records the ENTIRE build environment - sources,
    # inputs, build commands, runner image. Changed inputs => changed digests
    # => slsa-verifier rejects.
    $ResolvedProvenanceName = $SLSA_PROVENANCE_FILENAME
    $SlsaProvenancePath     = Join-Path $Staging $ResolvedProvenanceName
    $ProvenanceUrl          = "$RelBase/$ResolvedProvenanceName"

    try {
        Invoke-WebRequest -Uri $ProvenanceUrl -OutFile $SlsaProvenancePath -UseBasicParsing | Out-Null
    } catch {
        Remove-Item -LiteralPath $SlsaProvenancePath -Force -ErrorAction SilentlyContinue
        $ResolvedProvenanceName = $LEGACY_SLSA_PROVENANCE_FILENAME
        $SlsaProvenancePath     = Join-Path $Staging $ResolvedProvenanceName
        $ProvenanceUrl          = "$RelBase/$ResolvedProvenanceName"
        try {
            Invoke-WebRequest -Uri $ProvenanceUrl -OutFile $SlsaProvenancePath -UseBasicParsing | Out-Null
        } catch {
            Write-VerifyErr "  failed to fetch SLSA provenance from $RelBase/$SLSA_PROVENANCE_FILENAME or $ProvenanceUrl"
            Write-VerifyErr "  is the tag '$Tag' actually a Wave-3 release with SLSA L3 provenance?"
            exit 1
        }
    }
    Write-VerifyOk "      SLSA provenance downloaded ($ResolvedProvenanceName)"
    # AXIS-C INVOCATION (part 1): slsa-verifier verify-artifact pins:
    #   --source-uri:  the repo whose build emitted the provenance (must
    #                  match EXPECTED_REPO)
    #   --source-tag:  the exact release tag the provenance was generated
    #                  for (defends against provenance-from-old-tag replay)
    #   positional:    the artifact whose digest must appear in the
    #                  provenance's `subject` array
    # slsa-verifier internally fetches the SLSA generator's builder identity
    # from the bundled Sigstore cert, cross-checks it against the SLSA
    # generator's own pinned issuer/identity, and rejects any mismatch. A
    # failure here means the artifact was NOT produced by the attested
    # build, OR the provenance is for a different tag, OR the source-repo
    # does not match. All three are fail-closed.
    & $SlsaVerifierBin verify-artifact `
        --provenance-path $SlsaProvenancePath `
        --source-uri      $EXPECTED_SLSA_SOURCE_URI `
        --source-tag      $Tag `
        $Artifact
    if ($LASTEXITCODE -ne 0) {
        Write-VerifyErr '  axis C (SLSA L3): slsa-verifier verify-artifact FAILED.'
        Write-VerifyErr '  the SLSA provenance does NOT attest to a build of install.ps1'
        Write-VerifyErr "  from $EXPECTED_SLSA_SOURCE_URI @ tag $Tag."
        Write-VerifyErr '  refusing to execute - Wave 3 demands 3-of-3 axes to pass.'
        exit 1
    }
    Write-VerifyOk "      axis C OK (SLSA L3: source=$EXPECTED_SLSA_SOURCE_URI, tag=$Tag)"
    # --------------------------------------------------------------- content-anchor layout pin (axis C, part 2)
    Write-VerifyStage '10/13' 'Verifying content-anchor layout functionary pin (axis C - supply-chain layout match)'
    # WAVE-5 HONESTY NOTE (audit Finding 3): the layout document is in-toto-
    # shaped but UNSIGNED - authenticity comes from this signed verifier
    # byte-comparing its identity_regexp against EXPECTED_INTOTO_IDENTITY_REGEXP.
    # The document is NOT a spec-compliant in-toto signed layout.

    # Fetch the in-toto layout template uploaded alongside the artifacts. SA-2
    # is responsible for uploading $INTOTO_LAYOUT_FILENAME to the same release.
    # The layout declares which functionary identity is allowed to sign the
    # build step. We cross-check that:
    #
    #   (a) the layout's functionary identity_regexp equals our pinned
    #       expected string (EXPECTED_INTOTO_IDENTITY_REGEXP) - defends
    #       against an attacker who swaps the layout in the release to
    #       widen the regexp;
    #   (b) the regexp is NOT ".*" or any other catch-all (sanity check
    #       that would also catch a typoed or maliciously-loosened pin);
    #   (c) the issuer URL matches EXPECTED_OIDC_ISSUER, tying the layout's
    #       functionary back to the same OIDC root axis A trusts.
    #
    # A discrepancy between the layout-as-uploaded and the layout-as-pinned
    # means the supply-chain layout has been tampered with - fail-closed.
    $LayoutPath = Join-Path $Staging $INTOTO_LAYOUT_FILENAME
    $LayoutUrl  = "$RelBase/$INTOTO_LAYOUT_FILENAME"

    try {
        Invoke-WebRequest -Uri $LayoutUrl -OutFile $LayoutPath -UseBasicParsing | Out-Null
    } catch {
        Write-VerifyErr "  failed to fetch in-toto layout from $LayoutUrl"
        Write-VerifyErr '  is the release missing the layout.template.json upload?'
        exit 1
    }

    $LayoutJson = Get-Content -Raw -Path $LayoutPath | ConvertFrom-Json

    # Wave-5 audit Finding 3: document renamed from "_type":"layout" (which
    # implied a signed in-toto layout) to "_type":"content-anchor" (an
    # honest description). Accept either during the v0.5 -> v0.6 transition.
    if (($LayoutJson._type -ne 'content-anchor') -and ($LayoutJson._type -ne 'layout')) {
        Write-VerifyErr "  layout._type not in {'content-anchor','layout'} (got '$($LayoutJson._type)') - refusing."
        exit 1
    }

    # Walk every declared key and find the Sigstore/OIDC functionary entry.
    # We accept exactly one such functionary (more would mean the layout
    # allows multiple build identities, which we did not authorise).
    $OidcEntries = @()
    if (-not $LayoutJson.keys) {
        Write-VerifyErr '  layout.keys is empty - no functionary pinned - refusing.'
        exit 1
    }
    foreach ($keyId in $LayoutJson.keys.PSObject.Properties.Name) {
        $kdef = $LayoutJson.keys.$keyId
        $kval = $kdef.keyval
        if ($kval -and (($kval.PSObject.Properties.Name -contains 'identity_regexp') -or ($kval.PSObject.Properties.Name -contains 'issuer'))) {
            $OidcEntries += [PSCustomObject]@{
                KeyId  = $keyId
                Regexp = $kval.identity_regexp
                Issuer = $kval.issuer
            }
        }
    }

    if ($OidcEntries.Count -eq 0) {
        Write-VerifyErr '  layout has no OIDC functionary entry (looking for keyval.identity_regexp) - refusing.'
        exit 1
    }
    if ($OidcEntries.Count -ne 1) {
        Write-VerifyErr "  layout has $($OidcEntries.Count) OIDC functionary entries; exactly 1 required - refusing."
        exit 1
    }

    $LayoutEntry = $OidcEntries[0]
    if (-not $LayoutEntry.Regexp) {
        Write-VerifyErr "  functionary $($LayoutEntry.KeyId) missing keyval.identity_regexp - refusing."
        exit 1
    }
    if (-not $LayoutEntry.Issuer) {
        Write-VerifyErr "  functionary $($LayoutEntry.KeyId) missing keyval.issuer - refusing."
        exit 1
    }

    # Anti-corner-cutting: reject catch-all regexps explicitly. If a future
    # layout author tries to "simplify" the pin with .* this stage breaks
    # loudly instead of silently accepting any signer.
    $CatchAlls = @('.*', '.+', '^.*$', '^.+$', '')
    if ($CatchAlls -contains $LayoutEntry.Regexp) {
        Write-VerifyErr "  functionary identity_regexp is a catch-all ('$($LayoutEntry.Regexp)') - refusing."
        exit 1
    }

    if ($LayoutEntry.Regexp -cne $EXPECTED_INTOTO_IDENTITY_REGEXP) {
        Write-VerifyErr '  identity_regexp mismatch:'
        Write-VerifyErr "    expected: $EXPECTED_INTOTO_IDENTITY_REGEXP"
        Write-VerifyErr "    actual:   $($LayoutEntry.Regexp)"
        Write-VerifyErr '  refusing to execute - supply-chain layout has drifted from the pin.'
        exit 1
    }
    if ($LayoutEntry.Issuer -cne $EXPECTED_OIDC_ISSUER) {
        Write-VerifyErr '  issuer mismatch:'
        Write-VerifyErr "    expected: $EXPECTED_OIDC_ISSUER"
        Write-VerifyErr "    actual:   $($LayoutEntry.Issuer)"
        Write-VerifyErr '  refusing.'
        exit 1
    }
    Write-VerifyOk "      axis C OK (in-toto layout: keyid=$($LayoutEntry.KeyId))"
    Write-VerifyOk "      identity_regexp pin: $EXPECTED_INTOTO_IDENTITY_REGEXP"
    # --------------------------------------------------------------- classical axes complete
    Write-VerifyStage '11/13' 'All classical axes passed (axes A+B+C). Entering Wave 4 PQ transition'
    Write-Host ''

    # --------------------------------------------------------------- post-quantum signature fetch (axis D, part 1)
    Write-VerifyStage "12/13" "Fetching ML-DSA-65 post-quantum signature + released pubkey (axis D - FIPS 204)"
    # Released-asset filenames follow the workflow's upload convention:
    #   install.ps1.mldsa.sig - ML-DSA-65 raw signature (~3309 bytes)
    #   pq-mldsa65.pub.pem    - pubkey asset for fingerprint cross-check
    $MldsaSig          = Join-Path $Staging ('install.ps1' + $PQ_MLDSA65_SIG_EXT)
    $PqInlinedPubkey   = Join-Path $Staging 'pq-mldsa65.pub.inlined'
    $PqReleasedPubkey  = Join-Path $Staging 'pq-mldsa65.pub.released'

    # Write the inlined pubkey to disk; openssl.exe -verify wants a file path.
    Set-Content -Path $PqInlinedPubkey -Value $PQ_MLDSA65_PUBKEY_PEM -Encoding ascii -NoNewline

    # Fetch the signature. Failure here means the release was published WITHOUT
    # the Wave 4 PQ asset; we treat that as a hard failure unless the operator
    # sets $env:JARVIS_INSTALL_ALLOW_NO_PQ=1 (loud-logged so an auditor sees it).
    $PqSigAvailable = $true
    try {
        Invoke-WebRequest -Uri ("$RelBase/install.ps1$PQ_MLDSA65_SIG_EXT") -OutFile $MldsaSig -UseBasicParsing | Out-Null
    } catch {
        Write-VerifyErr "  failed to fetch $RelBase/install.ps1$PQ_MLDSA65_SIG_EXT"
        Write-VerifyErr '  this release does NOT publish a Wave 4 ML-DSA-65 signature for install.ps1.'
        if ($env:JARVIS_INSTALL_ALLOW_NO_PQ -ne '1') {
            Write-VerifyErr '  refusing - Wave 4 axis D requires <artifact>.mldsa.sig per release.'
            Write-VerifyErr '  if this is a legacy (pre-Wave-4) tag, set $env:JARVIS_INSTALL_ALLOW_NO_PQ=1 to'
            Write-VerifyErr '  bypass axis D (classical axes A+B+C still enforced); read TRUST_ROOT.md section 5 first.'
            exit 1
        }
        Write-VerifyErr '  proceeding under $env:JARVIS_INSTALL_ALLOW_NO_PQ=1 (override acknowledged; axis D bypassed).'
        $PqSigAvailable = $false
    }

    # Fetch released pubkey and assert SHA-256(DER(SPKI)) equality vs inlined.
    $PqPubkeyReleasedAvailable = $true
    try {
        Invoke-WebRequest -Uri "$RelBase/$PQ_MLDSA65_PUBKEY_ASSET_NAME" -OutFile $PqReleasedPubkey -UseBasicParsing | Out-Null
    } catch {
        Write-VerifyErr "  failed to fetch $RelBase/$PQ_MLDSA65_PUBKEY_ASSET_NAME"
        Write-VerifyErr '  the release MUST publish the ML-DSA-65 public key as a cross-check asset.'
        if ($env:JARVIS_INSTALL_ALLOW_NO_PQ -ne '1') {
            exit 1
        }
        Write-VerifyErr '  proceeding under $env:JARVIS_INSTALL_ALLOW_NO_PQ=1 (override acknowledged).'
        $PqPubkeyReleasedAvailable = $false
    }

    # Inlined-pubkey fingerprint cross-check (defense vs in-script tamper).
    # The Get-PubkeyFingerprint helper computes SHA-256(DER(SPKI)) without
    # needing openssl.exe on PATH - works on any Windows host.
    $PqInlinedFp = Get-PubkeyFingerprint $PQ_MLDSA65_PUBKEY_PEM
    if (-not $PqInlinedFp) {
        Write-VerifyErr '  could not compute fingerprint of inlined ML-DSA-65 pubkey - refusing.'
        exit 1
    }
    if ($PqInlinedFp -ne $PQ_MLDSA65_PUBKEY_FINGERPRINT) {
        Write-VerifyErr '  inlined ML-DSA-65 pubkey fingerprint mismatch!'
        Write-VerifyErr "    expected (pinned in verifier): $PQ_MLDSA65_PUBKEY_FINGERPRINT"
        Write-VerifyErr "    actual   (heredoc):            $PqInlinedFp"
        Write-VerifyErr '  this script has been tampered with - refusing.'
        exit 1
    }
    if ($PqPubkeyReleasedAvailable) {
        $PqReleasedFp = Get-PubkeyFingerprint (Get-Content -Raw -Path $PqReleasedPubkey)
        if (-not $PqReleasedFp) {
            Write-VerifyErr '  could not compute fingerprint of released ML-DSA-65 pubkey - refusing.'
            exit 1
        }
        if ($PqReleasedFp -ne $PQ_MLDSA65_PUBKEY_FINGERPRINT) {
            Write-VerifyErr '  released ML-DSA-65 pubkey fingerprint mismatch!'
            Write-VerifyErr "    expected (pinned in verifier): $PQ_MLDSA65_PUBKEY_FINGERPRINT"
            Write-VerifyErr "    actual   (release asset):      $PqReleasedFp"
            Write-VerifyErr '  the published pq-mldsa65.pub.pem does NOT match the verifier pin - refusing.'
            exit 1
        }
    }
    if ($PqSigAvailable) {
        Write-VerifyOk "      PQ signature fetched ($MldsaSig)"
    } else {
        Write-VerifyWarn '      PQ signature fetch BYPASSED via $env:JARVIS_INSTALL_ALLOW_NO_PQ=1'
    }
    Write-VerifyOk "      ML-DSA-65 pubkey fingerprint OK ($PQ_MLDSA65_PUBKEY_FINGERPRINT)"
    # --------------------------------------------------------------- ML-DSA-65 verify (axis D, part 2) + handoff
    Write-VerifyStage '13/13' 'Verifying ML-DSA-65 post-quantum signature (axis D) and handing off to install.ps1'
    # TRANSITION MODE gate:
    #   - If openssl.exe >= 3.5 is on PATH: verify the ML-DSA-65 signature
    #     hard-closed; any failure aborts.
    #   - Otherwise: SKIP with a clear WARNING. Classical axes A+B+C have
    #     already validated, so the installer is still authenticated against
    #     three independent trust roots. The warning is loud and explicit so
    #     the operator sees what is happening - never silent.
    $PqVerifyRan = $false
    if ($PqSigAvailable) {
        $OpensslCmd = Get-Command openssl.exe -ErrorAction SilentlyContinue
        $OpensslVersionLine = $null
        if ($OpensslCmd) {
            try {
                $OpensslVersionLine = (& openssl.exe version 2>&1 | Select-Object -First 1) -as [string]
            } catch {
                $OpensslVersionLine = $null
            }
        }
        # Require OpenSSL 3.5 or newer. Pattern matches "OpenSSL 3.5.x",
        # "OpenSSL 3.6+...", "OpenSSL 4.x+", "OpenSSL 10+...". Matches the
        # bash verifier's PQ_MLDSA65_MIN_OPENSSL_REGEX.
        $PqMinOpenSslRegex = 'OpenSSL\s+(3\.([5-9]|[1-9][0-9])|[4-9]\.|[1-9][0-9]+\.)'
        if (-not $OpensslVersionLine) {
            Write-VerifyWarn '  WARNING: openssl.exe is not on PATH - PQ verification SKIPPED (OpenSSL 3.5+ not available).'
            Write-VerifyWarn '  axis D (Wave 4 ML-DSA-65) was NOT verified on this host.'
            Write-VerifyWarn '  classical axes A+B+C have validated; proceeding in TRANSITION MODE.'
        } elseif ($OpensslVersionLine -match $PqMinOpenSslRegex) {
            # AXIS-D INVOCATION: openssl pkeyutl -verify (ML-DSA-65, raw-message).
            # The `-rawin` flag is FIPS 204 compliant: openssl runs SHAKE-256
            # internally per the standard. The signature blob is the raw
            # ~3309-byte FIPS 204 signature - matches the workflow's
            # `openssl pkeyutl -sign -rawin` output byte-for-byte.
            & openssl.exe pkeyutl -verify `
                -pubin -inkey $PqInlinedPubkey `
                -rawin -in $Artifact `
                -sigfile $MldsaSig
            if ($LASTEXITCODE -ne 0) {
                Write-VerifyErr '  axis D: ML-DSA-65 post-quantum signature check FAILED.'
                Write-VerifyErr "  install.ps1$PQ_MLDSA65_SIG_EXT does NOT validate against the pinned"
                Write-VerifyErr "  ML-DSA-65 pubkey (fingerprint $PQ_MLDSA65_PUBKEY_FINGERPRINT)."
                Write-VerifyErr '  refusing to execute - Wave 4 demands axis D to validate when openssl >= 3.5.'
                exit 1
            }
            $PqVerifyRan = $true
            Write-VerifyOk "      axis D OK (ML-DSA-65 / FIPS 204, key fingerprint=$PQ_MLDSA65_PUBKEY_FINGERPRINT)"
        } else {
            Write-VerifyWarn '  WARNING: PQ verification SKIPPED (OpenSSL 3.5+ not available).'
            Write-VerifyWarn "    local openssl: $OpensslVersionLine"
            Write-VerifyWarn '    required for axis D: OpenSSL 3.5 or newer (ML-DSA support landed in 3.5.0).'
            Write-VerifyWarn '  classical axes A+B+C have validated; proceeding in TRANSITION MODE.'
            Write-VerifyWarn '  to enforce axis D, install OpenSSL >= 3.5 and re-run.'
        }
    } else {
        Write-VerifyWarn '  WARNING: PQ verification SKIPPED (no .mldsa.sig fetched; $env:JARVIS_INSTALL_ALLOW_NO_PQ=1 set).'
    }
    if (-not $PqVerifyRan) {
        Write-VerifyWarn '      Wave 4 axis D status: SKIPPED (transition mode). axes A+B+C validated.'
    }
    Write-Host ''

    # ----------------------------------------------------------------------- payload-commit (axis E, Wave-5 audit Finding 2)
    Write-VerifyStage 'axis E' 'Verifying payload-commit pin (Wave-5 - binds cloned tree to signed commit)'
    # WAVE 5 PAYLOAD-COMMIT PIN - Wave-5 audit Finding 2.
    #
    # install.ps1 does `git clone --depth 1 --branch main`, and installer.py
    # does zero signature checks on the cloned tree. The four-axis chain
    # ends at the bootstrap - whatever is on `main` at install time runs
    # UNVERIFIED. The workflow emits `payload-commit.txt` containing the
    # exact commit SHA of the tagged release, signed with Wave 1+2+4 axes.
    # We authenticate it, extract the SHA, and export it to install.ps1
    # via $env:JARVIS_PAYLOAD_COMMIT. install.ps1 then `git checkout`s
    # that SHA so the cloned tree is bound to the commit that existed at
    # sign-time.

    $PayloadCommitFile      = Join-Path $Staging 'payload-commit.txt'
    $PayloadCommitSig       = Join-Path $Staging 'payload-commit.txt.sig'
    $PayloadCommitPem       = Join-Path $Staging 'payload-commit.txt.pem'
    $PayloadCommitBundle    = Join-Path $Staging 'payload-commit.txt.bundle'
    $PayloadCommitCosignSig = Join-Path $Staging 'payload-commit.txt.cosign.sig'
    $PayloadCommitMldsaSig  = Join-Path $Staging 'payload-commit.txt.mldsa.sig'

    $PayloadCommitAvailable = $true
    try {
        Invoke-WebRequest -Uri "$RelBase/payload-commit.txt" -OutFile $PayloadCommitFile -UseBasicParsing -ErrorAction Stop | Out-Null
    } catch {
        Write-VerifyWarn "  payload-commit.txt not present in release $Tag (likely a pre-Wave-5 tag)."
        if ($env:JARVIS_INSTALL_ALLOW_NO_PAYLOAD_PIN -ne '1') {
            Write-VerifyErr '  Wave-5 axis E requires payload-commit.txt in the release.'
            Write-VerifyErr '  if this is a legacy (pre-Wave-5) tag, set $env:JARVIS_INSTALL_ALLOW_NO_PAYLOAD_PIN=1'
            Write-VerifyErr '  to bypass axis E. The classical axes still enforce install.ps1 authenticity,'
            Write-VerifyErr '  but the cloned tree is NOT bound to a signed commit. Read TRUST_ROOT.md section 10.'
            exit 1
        }
        Write-VerifyWarn '  proceeding under $env:JARVIS_INSTALL_ALLOW_NO_PAYLOAD_PIN=1 (override acknowledged; axis E bypassed).'
        $PayloadCommitAvailable = $false
    }

    if ($PayloadCommitAvailable) {
        foreach ($name in 'payload-commit.txt.sig','payload-commit.txt.pem','payload-commit.txt.bundle','payload-commit.txt.cosign.sig') {
            try {
                Invoke-WebRequest -Uri "$RelBase/$name" -OutFile (Join-Path $Staging $name) -UseBasicParsing -ErrorAction Stop | Out-Null
            } catch {
                Write-VerifyErr "  failed to fetch $RelBase/$name - refusing."
                Write-VerifyErr '  Wave-5 axis E requires complete signing trio + offline-ceremony sig for payload-commit.txt.'
                exit 1
            }
        }

        # AXIS-A on payload-commit.txt. The identity is install.ps1's own, which stage
        # [7/13] bound to the requested tag: a file of another release is refused.
        & $CosignBin verify-blob `
            --certificate                  $PayloadCommitPem `
            --signature                    $PayloadCommitSig `
            --bundle                       $PayloadCommitBundle `
            --certificate-identity         $CertSan `
            --certificate-oidc-issuer      $EXPECTED_OIDC_ISSUER `
            --insecure-ignore-tlog=false `
            $PayloadCommitFile
        if ($LASTEXITCODE -ne 0) {
            Write-VerifyErr '  axis E (payload-commit): axis A (cosign keyless) verification FAILED.'
            Write-VerifyErr '  payload-commit.txt is NOT signed by the same workflow for the requested release.'
            Write-VerifyErr '  refusing - possible attacker-substituted commit pin.'
            exit 1
        }

        # AXIS-B on payload-commit.txt
        & $CosignBin verify-blob `
            --key       $InlinedPubkey `
            --signature $PayloadCommitCosignSig `
            --insecure-ignore-tlog `
            $PayloadCommitFile
        if ($LASTEXITCODE -ne 0) {
            Write-VerifyErr '  axis E (payload-commit): axis B (offline-ceremony Ed25519) verification FAILED.'
            Write-VerifyErr '  refusing - possible attacker-substituted commit pin bypassing axis B.'
            exit 1
        }

        # AXIS-D on payload-commit.txt (transition-mode)
        $PqOk = $false
        try {
            Invoke-WebRequest -Uri "$RelBase/payload-commit.txt.mldsa.sig" -OutFile $PayloadCommitMldsaSig -UseBasicParsing -ErrorAction Stop | Out-Null
            $PqOk = $true
        } catch {
            Assert-PqSignatureWaived 'payload-commit.txt'
        }
        if ($PqOk) {
            $OpensslCmd2 = Get-Command openssl.exe -ErrorAction SilentlyContinue
            $OpensslVer2 = $null
            if ($OpensslCmd2) {
                try { $OpensslVer2 = (& openssl.exe version 2>&1 | Select-Object -First 1) -as [string] } catch { $OpensslVer2 = $null }
            }
            $PqMinRegex2 = 'OpenSSL\s+(3\.([5-9]|[1-9][0-9])|[4-9]\.|[1-9][0-9]+\.)'
            if ($OpensslVer2 -and ($OpensslVer2 -match $PqMinRegex2)) {
                & openssl.exe pkeyutl -verify `
                    -pubin -inkey $PqInlinedPubkey `
                    -rawin -in $PayloadCommitFile `
                    -sigfile $PayloadCommitMldsaSig
                if ($LASTEXITCODE -ne 0) {
                    Write-VerifyErr '  axis E (payload-commit): axis D (ML-DSA-65) verification FAILED.'
                    Write-VerifyErr '  refusing - possible attacker-substituted commit pin bypassing axis D.'
                    exit 1
                }
                Write-VerifyOk '      axis E PQ-verify OK (ML-DSA-65)'
            } else {
                Write-VerifyWarn '  WARNING: axis E PQ verification SKIPPED on payload-commit.txt (OpenSSL 3.5+ not available).'
            }
        }

        $PayloadCommit = (Get-Content -Raw -Path $PayloadCommitFile).Trim()
        if ($PayloadCommit -notmatch '^[0-9a-f]{40}([0-9a-f]{24})?$') {
            Write-VerifyErr '  axis E: payload-commit.txt content is NOT a well-formed git SHA (40 hex or 64 hex).'
            Write-VerifyErr "    got: $PayloadCommit"
            Write-VerifyErr '  refusing - possible tamper or generation bug.'
            exit 1
        }
        $env:JARVIS_PAYLOAD_COMMIT = $PayloadCommit
        Write-VerifyOk "      axis E OK (payload commit pinned to $PayloadCommit)"
    } else {
        Write-VerifyWarn '      axis E SKIPPED via $env:JARVIS_INSTALL_ALLOW_NO_PAYLOAD_PIN=1 - install.ps1 will NOT pin the clone to a signed commit.'
    }
    Write-Host ''

    # ------------------------------------------------------------------- requirements.txt (Wave 6 - PyPI transitive hash pin)
    Write-VerifyStage 'wave 6' 'Fetching + authenticating requirements.txt (PyPI transitive hash pin)'
    # See install-verify.sh for the full rationale. Defends against the
    # 2018 event-stream npm pattern + 2024 polyfill.io CDN pattern.
    $ReqFile         = Join-Path $Staging 'requirements.txt'
    $ReqSig          = Join-Path $Staging 'requirements.txt.sig'
    $ReqPem          = Join-Path $Staging 'requirements.txt.pem'
    $ReqBundle       = Join-Path $Staging 'requirements.txt.bundle'
    $ReqCosignSig    = Join-Path $Staging 'requirements.txt.cosign.sig'
    $ReqMldsaSig     = Join-Path $Staging 'requirements.txt.mldsa.sig'

    $ReqAvailable = $true
    try {
        Invoke-WebRequest -Uri "$RelBase/requirements.txt" -OutFile $ReqFile -UseBasicParsing -ErrorAction Stop | Out-Null
    } catch {
        Write-VerifyWarn "  requirements.txt not present in release $Tag (likely a pre-Wave-6 tag)."
        if ($env:JARVIS_INSTALL_ALLOW_NO_PIP_HASHES -ne '1') {
            Write-VerifyErr '  Wave 6 requires the hash-pinned lockfile in the release.'
            Write-VerifyErr '  if this is a legacy (pre-Wave-6) tag, set'
            Write-VerifyErr '  $env:JARVIS_INSTALL_ALLOW_NO_PIP_HASHES=1 to bypass.'
            Write-VerifyErr '  read docs/supply-chain/threat-model.md section 11 first.'
            exit 1
        }
        Write-VerifyWarn '  proceeding under $env:JARVIS_INSTALL_ALLOW_NO_PIP_HASHES=1 (override acknowledged).'
        $ReqAvailable = $false
    }

    if ($ReqAvailable) {
        foreach ($name in 'requirements.txt.sig','requirements.txt.pem','requirements.txt.bundle','requirements.txt.cosign.sig') {
            try {
                Invoke-WebRequest -Uri "$RelBase/$name" -OutFile (Join-Path $Staging $name) -UseBasicParsing -ErrorAction Stop | Out-Null
            } catch {
                Write-VerifyErr "  failed to fetch $RelBase/$name - refusing."
                Write-VerifyErr '  Wave 6 requires the complete signing trio + offline-ceremony sig for requirements.txt.'
                exit 1
            }
        }

        # AXIS-A on requirements.txt (Fulcio keyless), same tag as install.ps1
        & $CosignBin verify-blob `
            --certificate                   $ReqPem `
            --signature                     $ReqSig `
            --bundle                        $ReqBundle `
            --certificate-identity          $CertSan `
            --certificate-oidc-issuer       $EXPECTED_OIDC_ISSUER `
            --insecure-ignore-tlog=false `
            $ReqFile
        if ($LASTEXITCODE -ne 0) {
            Write-VerifyErr '  Wave 6: axis A (cosign keyless) verification on requirements.txt FAILED.'
            Write-VerifyErr '  requirements.txt is NOT signed by the same workflow for the requested release.'
            Write-VerifyErr '  refusing - possible attacker-substituted dependency lockfile.'
            exit 1
        }
        Write-VerifyOk '      Wave 6 axis A OK (Fulcio keyless on requirements.txt)'
        # AXIS-B on requirements.txt (offline-ceremony Ed25519)
        & $CosignBin verify-blob `
            --key                           $InlinedPubkey `
            --signature                     $ReqCosignSig `
            --insecure-ignore-tlog `
            $ReqFile
        if ($LASTEXITCODE -ne 0) {
            Write-VerifyErr '  Wave 6: axis B (offline-ceremony Ed25519) verification on requirements.txt FAILED.'
            Write-VerifyErr '  refusing - possible attacker-substituted lockfile bypassing axis B.'
            exit 1
        }
        Write-VerifyOk '      Wave 6 axis B OK (Ed25519 offline-ceremony on requirements.txt)'
        # AXIS-D on requirements.txt (ML-DSA-65, transition mode)
        $ReqMldsaAvailable = $true
        try {
            Invoke-WebRequest -Uri "$RelBase/requirements.txt.mldsa.sig" -OutFile $ReqMldsaSig -UseBasicParsing -ErrorAction Stop | Out-Null
        } catch {
            Assert-PqSignatureWaived 'requirements.txt'
            $ReqMldsaAvailable = $false
        }
        if ($ReqMldsaAvailable) {
            $OpensslVersionLine2 = $null
            try { $OpensslVersionLine2 = (& openssl.exe version 2>$null | Out-String).Trim() } catch {}
            $PqMinOpenSslRegex2 = 'OpenSSL\s+(3\.([5-9]|[1-9][0-9])|[4-9]\.|[1-9][0-9]+\.)'
            if ($OpensslVersionLine2 -and ($OpensslVersionLine2 -match $PqMinOpenSslRegex2)) {
                & openssl.exe pkeyutl -verify `
                    -pubin -inkey $PqInlinedPubkey `
                    -rawin -in $ReqFile `
                    -sigfile $ReqMldsaSig
                if ($LASTEXITCODE -ne 0) {
                    Write-VerifyErr '  Wave 6: axis D (ML-DSA-65) verification on requirements.txt FAILED.'
                    Write-VerifyErr '  refusing - possible attacker-substituted lockfile bypassing axis D.'
                    exit 1
                }
                Write-VerifyOk '      Wave 6 axis D OK (ML-DSA-65 / FIPS 204 on requirements.txt)'
            } else {
                Write-VerifyWarn '  WARNING: Wave 6 axis D verification SKIPPED on requirements.txt (OpenSSL 3.5+ not available).'
            }
        }

        # Hash-pin floor sanity check (Wave 6 DoD: >= 50 '--hash=sha256:' lines).
        $HashLineCount = (Select-String -Path $ReqFile -Pattern '^\s*--hash=sha256:' -AllMatches | Measure-Object).Count
        if ($HashLineCount -lt 50) {
            Write-VerifyErr "  Wave 6: requirements.txt only carries $HashLineCount '--hash=sha256:' lines (< 50 required)."
            Write-VerifyErr '  refusing - lockfile does not satisfy the Wave 6 hash-pin floor.'
            exit 1
        }
        Write-VerifyOk "      Wave 6 hash-pin floor OK ($HashLineCount '--hash=sha256:' lines)"
        $env:JARVIS_AUTHENTICATED_REQUIREMENTS = $ReqFile
        Write-VerifyOk '      Wave 6 lockfile authenticated and exported as $env:JARVIS_AUTHENTICATED_REQUIREMENTS'
    } else {
        Write-VerifyWarn '      Wave 6 SKIPPED via $env:JARVIS_INSTALL_ALLOW_NO_PIP_HASHES=1 - install.ps1 will NOT install with --require-hashes.'
    }
    Write-Host ''

    # PowerShell args propagation is awkward when invoked via `iex`; we
    # forward $args verbatim. The bytes have been authenticated by the
    # CLASSICAL THREE axes (Fulcio keyless A, offline ceremony B, SLSA L3
    # + in-toto C), the POST-QUANTUM fourth axis D (ML-DSA-65, when openssl
    # >= 3.5), AND the Wave-5 payload-commit pin (axis E) which install.ps1
    # consumes via $env:JARVIS_PAYLOAD_COMMIT to bind the cloned tree to
    # the signed commit. When axis D or E degrade to TRANSITION MODE, the
    # remaining axes still guarantee the bytes - every degradation is
    # loud-logged so an auditor sees it in the transcript.
    & powershell -ExecutionPolicy Bypass -File $Artifact @args
    exit $LASTEXITCODE
}
finally {
    Remove-Item -Recurse -Force -Path $Staging -ErrorAction SilentlyContinue
    # They describe this release only, and this window may install another one later.
    Remove-Item Env:JARVIS_PAYLOAD_COMMIT, Env:JARVIS_AUTHENTICATED_REQUIREMENTS -ErrorAction SilentlyContinue
}
