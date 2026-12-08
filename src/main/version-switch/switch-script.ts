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
  /** Starts the version still installed (after a failure or a reattach). */
  relaunch: string[]
}

export interface ScriptOutcome {
  jobId: string
  status: 'ok' | 'failed'
  failure?: VersionInstallFailure
  /** wait | move | install */
  stage?: string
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
  open "$2"
}

install_appimage() {
  tmp="$2.new-$$"
  if ! cp -- "$1" "$tmp" || ! chmod 755 "$tmp" || ! mv -f -- "$tmp" "$2"; then rm -f "$tmp"; return 20; fi
  nohup "$2" >/dev/null 2>&1 &
}
`

export function buildShScript(job: ScriptJob): string {
  const lines: string[] = [
    '#!/bin/sh',
    '# Navide version switch: runs once after the App has quit.',
    `OUT=${shQuote(job.outcomePath)}`,
    `JOB=${shQuote(job.jobId)}`,
    'DONE=0',
    'outcome() {',
    `  printf '{"jobId":"%s","status":"%s","failure":"%s","stage":"%s","at":"%s"}\\n' "$JOB" "$1" "$2" "$3" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$OUT.tmp" && mv -f -- "$OUT.tmp" "$OUT"`,
    '}',
    'relaunch() {',
    `  nohup ${job.relaunch.map(shQuote).join(' ')} >/dev/null 2>&1 &`,
    '}',
    'undo() {',
  ]
  for (let n = job.moves.length; n >= 1; n--) {
    const m = job.moves[n - 1]
    lines.push(`  [ "$DONE" -ge ${n} ] && mv -- ${shQuote(m.to)} ${shQuote(m.from)}`)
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

  job.moves.forEach((m, index) => {
    const n = index + 1
    lines.push(
      `if [ -e ${shQuote(m.to)} ] || ! mv -- ${shQuote(m.from)} ${shQuote(m.to)}; then`,
      `  undo; outcome failed separate-data-failed move; relaunch; exit 1`,
      'fi',
      `DONE=${n}`,
    )
  })

  if (job.kind === 'reattach' || !job.install) {
    lines.push('outcome ok "" ""', 'relaunch', 'exit 0')
  } else {
    lines.push(
      `if ! ${shInstall(job.install)}; then`,
      '  undo; outcome failed install-failed install; relaunch; exit 1',
      'fi',
      'outcome ok "" ""',
      'exit 0',
    )
  }
  return `${lines.join('\n')}\n`
}

export function buildPs1Script(job: ScriptJob): string {
  if (job.install && job.install.type !== 'command') throw new Error(`${job.install.type} is not a Windows install step`)
  const moves = job.moves
    .map((m) => `  @{ From = ${psQuote(m.from)}; To = ${psQuote(m.to)} }`)
    .join(",\n")
  const [exe, ...args] = job.install?.type === 'command' ? job.install.argv : []
  const [relaunchExe, ...relaunchArgs] = job.relaunch
  const argList = (values: string[]): string => (values.length ? `@(${values.map(psQuote).join(', ')})` : '@()')
  return `# Navide version switch: runs once after the App has quit.
$ErrorActionPreference = 'Stop'
$Out = ${psQuote(job.outcomePath)}
$JobId = ${psQuote(job.jobId)}
$Moves = @(
${moves}
)
$Done = 0

function Write-Outcome($Status, $Failure, $Stage) {
  $at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
  $json = '{"jobId":"' + $JobId + '","status":"' + $Status + '","failure":"' + $Failure + '","stage":"' + $Stage + '","at":"' + $at + '"}'
  [System.IO.File]::WriteAllText("$Out.tmp", $json)
  Move-Item -LiteralPath "$Out.tmp" -Destination $Out -Force
}

function Undo-Moves {
  for ($n = $script:Done; $n -ge 1; $n--) {
    $m = $Moves[$n - 1]
    try { Move-Item -LiteralPath $m.To -Destination $m.From } catch { }
  }
}

function Start-Current {
  $relaunchArgs = ${argList(relaunchArgs)}
  if ($relaunchArgs.Count -gt 0) { Start-Process -FilePath ${psQuote(relaunchExe ?? '')} -ArgumentList $relaunchArgs }
  else { Start-Process -FilePath ${psQuote(relaunchExe ?? '')} }
}

$deadline = (Get-Date).AddSeconds(${job.waitSeconds})
while (Get-Process -Id ${job.appPid} -ErrorAction SilentlyContinue) {
  if ((Get-Date) -ge $deadline) { Write-Outcome 'failed' '${moveFailure(job)}' 'wait'; exit 1 }
  Start-Sleep -Milliseconds 200
}

foreach ($m in $Moves) {
  try {
    if (Test-Path -LiteralPath $m.To) { throw "target exists: $($m.To)" }
    Move-Item -LiteralPath $m.From -Destination $m.To
    $Done++
  } catch {
    Undo-Moves; Write-Outcome 'failed' 'separate-data-failed' 'move'; Start-Current; exit 1
  }
}
${
  job.kind === 'reattach' || !job.install
    ? `Write-Outcome 'ok' '' ''
Start-Current
exit 0`
    : `try {
  $installArgs = ${argList(args)}
  if ($installArgs.Count -gt 0) { $p = Start-Process -FilePath ${psQuote(exe ?? '')} -ArgumentList $installArgs -Wait -PassThru }
  else { $p = Start-Process -FilePath ${psQuote(exe ?? '')} -Wait -PassThru }
  if ($p.ExitCode -ne 0) { throw "installer exited with $($p.ExitCode)" }
} catch {
  Undo-Moves; Write-Outcome 'failed' 'install-failed' 'install'; Start-Current; exit 1
}
Write-Outcome 'ok' '' ''
exit 0`
}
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
    return outcome
  } catch {
    return null
  }
}
