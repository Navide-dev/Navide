import type { VersionInstallFailure } from '../../shared/releaseCatalog'
import type { MovePlanItem } from './separate-data'

/**
 * The script that runs after the App has quit. It waits for the App process
 * to exit, renames the data aside (red versions) or back (reattach), runs the
 * installer and writes an outcome file the next start reads. Any failure
 * undoes the renames already done, skips the installer and starts the current
 * App again.
 *
 * A system shell runs it (/bin/sh on macOS and Linux, Windows PowerShell)
 * from a temp dir, not the App's own executable: the Windows installer must
 * be able to replace every file in the install dir, the running helper's
 * included. Every value is embedded as a single-quoted literal, so no path or
 * version is ever interpreted by the shell.
 */

export type InstallStep =
  /** Run a program and wait; exit code 0 is success. Windows NSIS uses this. */
  | { type: 'command'; argv: string[] }
  /** macOS: unpack the zip, check its signature and team, swap the bundle, open it. */
  | { type: 'mac-zip'; zip: string; bundlePath: string; teamId: string }
  /** Linux: replace the running AppImage file and start it. */
  | { type: 'appimage'; file: string; target: string }

export interface ScriptJob {
  jobId: string
  kind: 'install' | 'reattach'
  appPid: number
  version: string
  moves: MovePlanItem[]
  /** Where the script writes its outcome, beside the data dir. */
  outcomePath: string
  /** How long to wait for the App to exit. */
  waitSeconds: number
  /** install only. */
  install: InstallStep | null
  /** The installer checked again right before it runs (sha512, lowercase hex). */
  verify: { file: string; sha512Hex: string } | null
  /**
   * Red versions: the updater settings file in the fresh userData, given
   * "notify only" after the data went aside and before the install, so the
   * older version starts without downloading updates on its own.
   */
  heldSettingsFile: string | null
  /** Starts the installed version, after the outcome is written. */
  launchAfter: string[] | null
  /** Starts the version still installed (after a failure or a reattach). */
  relaunch: string[]
}

export interface ScriptOutcome {
  jobId: string
  status: 'ok' | 'failed'
  failure?: VersionInstallFailure
  /** wait | verify | move | settings | install */
  stage?: string
  /** Putting the data back after a failure did not fully work. */
  undo?: 'failed'
  /** Installed, but the installed version could not be started. */
  launch?: 'failed'
  at: string
}

export function shQuote(value: string): string {
  return `'${value.replace(/'/g, `'\\''`)}'`
}

/**
 * PowerShell reads the typographic quotes U+2018–U+201B as single quotes too,
 * so each of them is doubled like the ASCII one.
 */
export function psQuote(value: string): string {
  return `'${value.replace(/['\u2018\u2019\u201A\u201B]/g, (q) => q + q)}'`
}

function moveFailure(job: ScriptJob): VersionInstallFailure {
  return job.moves.length > 0 || job.kind === 'reattach' ? 'separate-data-failed' : 'install-failed'
}

function shInstall(step: InstallStep): string {
  switch (step.type) {
    case 'command':
      return step.argv.map(shQuote).join(' ')
    case 'mac-zip':
      // Embedded in a code requirement string, so only a real team id passes.
      if (!/^[A-Z0-9]{10}$/.test(step.teamId)) throw new Error('invalid team id')
      return [
        `install_mac ${shQuote(step.zip)} ${shQuote(step.bundlePath)} ${shQuote(step.teamId)}`,
      ].join('\n')
    case 'appimage':
      return `install_appimage ${shQuote(step.file)} ${shQuote(step.target)}`
  }
}

const SH_INSTALLERS = String.raw`
install_mac() {
  work=$(mktemp -d) || return 10
  if ! ditto -x -k "$1" "$work"; then rm -rf "$work"; return 11; fi
  app=$(find "$work" -maxdepth 1 -name '*.app' | head -n 1)
  if [ -z "$app" ]; then rm -rf "$work"; return 12; fi
  if ! codesign --verify --deep --strict -R="anchor apple generic and certificate leaf[subject.OU] = \"$3\"" "$app" >/dev/null 2>&1; then rm -rf "$work"; return 13; fi
  if ! spctl --assess --type execute "$app" >/dev/null 2>&1; then rm -rf "$work"; return 14; fi
  old="$2.previous-$$"
  if ! mv -- "$2" "$old"; then rm -rf "$work"; return 15; fi
  if ! mv -- "$app" "$2"; then mv -- "$old" "$2"; rm -rf "$work"; return 16; fi
  rm -rf "$old" "$work"
}

install_appimage() {
  tmp="$2.new-$$"
  if ! cp -- "$1" "$tmp" || ! chmod 755 "$tmp" || ! mv -f -- "$tmp" "$2"; then rm -f "$tmp"; return 20; fi
}

verify_file() {
  if command -v sha512sum >/dev/null 2>&1; then sum=$(sha512sum < "$1" | cut -d' ' -f1)
  else sum=$(shasum -a 512 < "$1" | cut -d' ' -f1); fi
  [ -n "$sum" ] && [ "$sum" = "$2" ]
}
`

export function buildShScript(job: ScriptJob): string {
  if (job.verify && !/^[0-9a-f]{128}$/.test(job.verify.sha512Hex)) throw new Error('invalid sha512')
  const lines: string[] = [
    '#!/bin/sh',
    '# Navide version switch: runs once after the App has quit.',
    `OUT=${shQuote(job.outcomePath)}`,
    `JOB=${shQuote(job.jobId)}`,
    'DONE=0',
    'UNDO=',
    'HELD=',
    // Remove this script's own private temp dir on the way out.
    'SELF_DIR=$(cd "$(dirname "$0")" && pwd)',
    `trap 'case "$(basename "$SELF_DIR")" in navide-version-switch-*) rm -rf -- "$SELF_DIR";; esac' EXIT`,
    'outcome() {',
    `  printf '{"jobId":"%s","status":"%s","failure":"%s","stage":"%s","undo":"%s","launch":"","at":"%s"}\\n' "$JOB" "$1" "$2" "$3" "$UNDO" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$OUT.tmp" && mv -f -- "$OUT.tmp" "$OUT"`,
    '}',
    'relaunch() {',
    `  nohup ${job.relaunch.map(shQuote).join(' ')} >/dev/null 2>&1 &`,
    '}',
    // Never moves into a folder that is back in the way: that would nest the
    // data instead of restoring it. A move that cannot go back is reported.
    'put_back() {',
    '  if [ -e "$2" ] || [ ! -e "$1" ] || ! mv -- "$1" "$2"; then UNDO=failed; fi',
    '}',
    'undo() {',
  ]
  if (job.heldSettingsFile) {
    lines.push(
      `  if [ -n "$HELD" ]; then rm -f -- ${shQuote(job.heldSettingsFile)}; rmdir -- ${shQuote(dirnameOf(job.heldSettingsFile))} 2>/dev/null; fi`,
    )
  }
  for (let n = job.moves.length; n >= 1; n--) {
    const m = job.moves[n - 1]
    lines.push(`  [ "$DONE" -ge ${n} ] && put_back ${shQuote(m.to)} ${shQuote(m.from)}`)
  }
  lines.push('  return 0', '}', SH_INSTALLERS)

  // Wait for the App to exit, in 0.2 s steps.
  lines.push(
    'i=0',
    `while kill -0 ${job.appPid} 2>/dev/null; do`,
    '  i=$((i + 1))',
    `  if [ "$i" -ge ${job.waitSeconds * 5} ]; then outcome failed ${moveFailure(job)} wait; exit 1; fi`,
    '  sleep 0.2',
    'done',
  )

  if (job.verify) {
    lines.push(
      `if ! verify_file ${shQuote(job.verify.file)} ${shQuote(job.verify.sha512Hex)}; then`,
      '  outcome failed checksum-mismatch verify; relaunch; exit 1',
      'fi',
    )
  }

  job.moves.forEach((m, index) => {
    const n = index + 1
    lines.push(
      `if [ -e ${shQuote(m.to)} ] || ! mv -- ${shQuote(m.from)} ${shQuote(m.to)}; then`,
      `  undo; outcome failed separate-data-failed move; relaunch; exit 1`,
      'fi',
      `DONE=${n}`,
    )
  })

  if (job.heldSettingsFile) {
    const file = shQuote(job.heldSettingsFile)
    lines.push(
      'HELD=1',
      `if ! mkdir -p -- ${shQuote(dirnameOf(job.heldSettingsFile))} || ! printf '{"autoDownload":false}\\n' > ${file}; then`,
      '  undo; outcome failed separate-data-failed settings; relaunch; exit 1',
      'fi',
    )
  }

  if (job.kind === 'reattach' || !job.install) {
    lines.push('outcome ok "" ""', 'relaunch', 'exit 0')
  } else {
    lines.push(
      `if ! ${shInstall(job.install)}; then`,
      '  undo; outcome failed install-failed install; relaunch; exit 1',
      'fi',
      'outcome ok "" ""',
    )
    if (job.launchAfter) lines.push(`nohup ${job.launchAfter.map(shQuote).join(' ')} >/dev/null 2>&1 &`)
    lines.push('exit 0')
  }
  return `${lines.join('\n')}\n`
}

function dirnameOf(path: string): string {
  const cut = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'))
  return cut > 0 ? path.slice(0, cut) : path
}

export function buildPs1Script(job: ScriptJob): string {
  if (job.install && job.install.type !== 'command') throw new Error(`${job.install.type} is not a Windows install step`)
  if (job.verify && !/^[0-9a-f]{128}$/.test(job.verify.sha512Hex)) throw new Error('invalid sha512')
  const moves = job.moves
    .map((m) => `  @{ From = ${psQuote(m.from)}; To = ${psQuote(m.to)} }`)
    .join(",\n")
  const [exe, ...args] = job.install?.type === 'command' ? job.install.argv : []
  const argList = (values: string[]): string => (values.length ? `@(${values.map(psQuote).join(', ')})` : '@()')
  const start = (argv: string[]): string => {
    const [file, ...rest] = argv
    return rest.length
      ? `Start-Process -FilePath ${psQuote(file ?? '')} -ArgumentList ${argList(rest)}`
      : `Start-Process -FilePath ${psQuote(file ?? '')}`
  }
  const held = job.heldSettingsFile
  return `# Navide version switch: runs once after the App has quit.
$ErrorActionPreference = 'Stop'
$Out = ${psQuote(job.outcomePath)}
$JobId = ${psQuote(job.jobId)}
$Moves = @(
${moves}
)
$Done = 0
$UndoState = ''
$LaunchState = ''
$Held = $false

function Exit-Switch($Code) {
  # Remove this script's own private temp dir on the way out.
  try {
    if ((Split-Path -Leaf $PSScriptRoot) -like 'navide-version-switch-*') { Remove-Item -LiteralPath $PSScriptRoot -Recurse -Force }
  } catch { }
  exit $Code
}

function Write-Outcome($Status, $Failure, $Stage) {
  $at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
  $json = '{"jobId":"' + $JobId + '","status":"' + $Status + '","failure":"' + $Failure + '","stage":"' + $Stage + '","undo":"' + $script:UndoState + '","launch":"' + $script:LaunchState + '","at":"' + $at + '"}'
  [System.IO.File]::WriteAllText("$Out.tmp", $json)
  Move-Item -LiteralPath "$Out.tmp" -Destination $Out -Force
}

function Undo-Moves {
${
  held
    ? `  if ($script:Held) {
    try { Remove-Item -LiteralPath ${psQuote(held)} -Force -ErrorAction SilentlyContinue } catch { }
    try {
      $dir = ${psQuote(dirnameOf(held))}
      if ((Test-Path -LiteralPath $dir) -and -not (Get-ChildItem -LiteralPath $dir -Force)) { Remove-Item -LiteralPath $dir -Force }
    } catch { }
  }
`
    : ''
}  for ($n = $script:Done; $n -ge 1; $n--) {
    $m = $Moves[$n - 1]
    # Never move into a folder that is back in the way: that would nest the data.
    if ((Test-Path -LiteralPath $m.From) -or -not (Test-Path -LiteralPath $m.To)) { $script:UndoState = 'failed'; continue }
    try { Move-Item -LiteralPath $m.To -Destination $m.From } catch { $script:UndoState = 'failed' }
  }
}

function Start-Current {
  ${start(job.relaunch)}
}

$deadline = (Get-Date).AddSeconds(${job.waitSeconds})
while (Get-Process -Id ${job.appPid} -ErrorAction SilentlyContinue) {
  if ((Get-Date) -ge $deadline) { Write-Outcome 'failed' '${moveFailure(job)}' 'wait'; Exit-Switch 1 }
  Start-Sleep -Milliseconds 200
}
${
  job.verify
    ? `
$hash = ''
# Hash through .NET, not the Utility module's cmdlet: a PowerShell 7 parent's
# PSModulePath can keep that module from loading in 5.1.
try {
  $stream = [System.IO.File]::OpenRead(${psQuote(job.verify.file)})
  try {
    $sha = [System.Security.Cryptography.SHA512]::Create()
    $hash = ([System.BitConverter]::ToString($sha.ComputeHash($stream)) -replace '-', '').ToLowerInvariant()
  } finally { $stream.Dispose() }
} catch { }
if ($hash -ne ${psQuote(job.verify.sha512Hex)}) { Write-Outcome 'failed' 'checksum-mismatch' 'verify'; Start-Current; Exit-Switch 1 }
`
    : ''
}
foreach ($m in $Moves) {
  try {
    if (Test-Path -LiteralPath $m.To) { throw "target exists: $($m.To)" }
    Move-Item -LiteralPath $m.From -Destination $m.To
    $Done++
  } catch {
    Undo-Moves; Write-Outcome 'failed' 'separate-data-failed' 'move'; Start-Current; Exit-Switch 1
  }
}
${
  held
    ? `
$Held = $true
try {
  New-Item -ItemType Directory -Force -Path ${psQuote(dirnameOf(held))} | Out-Null
  [System.IO.File]::WriteAllText(${psQuote(held)}, '{"autoDownload":false}')
} catch {
  Undo-Moves; Write-Outcome 'failed' 'separate-data-failed' 'settings'; Start-Current; Exit-Switch 1
}
`
    : ''
}
${
  job.kind === 'reattach' || !job.install
    ? `Write-Outcome 'ok' '' ''
Start-Current
Exit-Switch 0`
    : `try {
  $installArgs = ${argList(args)}
  if ($installArgs.Count -gt 0) { $p = Start-Process -FilePath ${psQuote(exe ?? '')} -ArgumentList $installArgs -Wait -PassThru }
  else { $p = Start-Process -FilePath ${psQuote(exe ?? '')} -Wait -PassThru }
  if ($p.ExitCode -ne 0) { throw "installer exited with $($p.ExitCode)" }
} catch {
  Undo-Moves; Write-Outcome 'failed' 'install-failed' 'install'; Start-Current; Exit-Switch 1
}
Write-Outcome 'ok' '' ''
${job.launchAfter ? psLaunchAfter(job.launchAfter) : ''}Exit-Switch 0`
}
`
}

/**
 * Start the installed version. Its file is checked first; when it is not
 * where the current one was, the install folder is searched for Navide*.exe.
 * A version that cannot be started is written into the outcome, never
 * dropped silently.
 */
function psLaunchAfter(argv: string[]): string {
  const [file, ...rest] = argv
  const args = rest.length ? ` -ArgumentList @(${rest.map(psQuote).join(', ')})` : ''
  return `$launch = ${psQuote(file ?? '')}
if (-not (Test-Path -LiteralPath $launch -PathType Leaf) -and -not (Get-Command -Name $launch -CommandType Application -ErrorAction SilentlyContinue)) {
  $launch = $null
  try {
    $dir = Split-Path -Parent ${psQuote(file ?? '')}
    if ($dir -and (Test-Path -LiteralPath $dir)) {
      $found = Get-ChildItem -LiteralPath $dir -Filter 'Navide*.exe' -File | Select-Object -First 1
      if ($found) { $launch = $found.FullName }
    }
  } catch { }
}
$started = $false
if ($launch) { try { Start-Process -FilePath $launch${args}; $started = $true } catch { } }
if (-not $started) { $script:LaunchState = 'failed'; Write-Outcome 'ok' '' '' }
`
}

/** Parse an outcome file; null when missing or unreadable. */
export function parseScriptOutcome(text: string | null): ScriptOutcome | null {
  if (!text) return null
  try {
    const doc = JSON.parse(text.replace(/^﻿/, '')) as Record<string, unknown>
    if (typeof doc.jobId !== 'string' || (doc.status !== 'ok' && doc.status !== 'failed') || typeof doc.at !== 'string') {
      return null
    }
    const outcome: ScriptOutcome = { jobId: doc.jobId, status: doc.status, at: doc.at }
    if (typeof doc.failure === 'string' && doc.failure) outcome.failure = doc.failure as VersionInstallFailure
    if (typeof doc.stage === 'string' && doc.stage) outcome.stage = doc.stage
    if (doc.undo === 'failed') outcome.undo = 'failed'
    if (doc.launch === 'failed') outcome.launch = 'failed'
    return outcome
  } catch {
    return null
  }
}
