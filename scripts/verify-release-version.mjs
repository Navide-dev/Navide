import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'

const expectedTag = process.argv[2]
const packageJson = JSON.parse(readFileSync('package.json', 'utf8'))
const packageVersion = packageJson.version

function capture(path, pattern, label) {
  const content = readFileSync(path, 'utf8')
  const match = content.match(pattern)
  if (!match) throw new Error(`Could not read ${label} from ${path}`)
  return match[1]
}

const versions = new Map([
  ['package.json', packageVersion],
  ['backend/pyproject.toml', capture('backend/pyproject.toml', /^version = "([^"]+)"/m, 'project version')],
  ['backend/agent_team_backend/__init__.py', capture('backend/agent_team_backend/__init__.py', /__version__ = "([^"]+)"/, 'module version')],
  ['backend/uv.lock', capture('backend/uv.lock', /name = "agent-team-backend"\nversion = "([^"]+)"/, 'locked backend version')],
])

const invalid = [...versions].filter(([, version]) => version !== packageVersion)
if (invalid.length) {
  const details = [...versions].map(([path, version]) => `${path}: ${version}`).join('\n')
  throw new Error(`Version sources are out of sync:\n${details}`)
}

if (!/^\d+\.\d+\.\d+$/.test(packageVersion)) {
  throw new Error(`Invalid semantic version in package.json: ${packageVersion}`)
}

if (expectedTag) {
  if (!/^v\d+\.\d+\.\d+$/.test(expectedTag)) {
    throw new Error(`Release tag must use vX.Y.Z syntax: ${expectedTag}`)
  }
  if (expectedTag !== `v${packageVersion}`) {
    throw new Error(`Release tag ${expectedTag} does not match package version v${packageVersion}`)
  }
}

// A page that waits for the release date holds this mark until it is filled in.
// Only a run with a tag, a real release, stops on it; without one it is a reminder.
const DATE_MARK = 'TODO-RELEASE-DATE'
const marks = spawnSync('git', ['grep', '-nF', DATE_MARK, '--', '*.md'], { encoding: 'utf8' })
// git grep: 0 found, 1 none, anything else did not search: no Git, or a source
// archive, which build.sh takes too.
if (marks.status !== 0 && marks.status !== 1) {
  const message = `Could not search the Markdown files for ${DATE_MARK}: ${marks.error?.message ?? marks.stderr.trim()}`
  if (expectedTag) throw new Error(message)
  console.warn(`WARNING: ${message}`)
}
if (marks.status === 0) {
  const places = marks.stdout.trim().split('\n').map((line) => line.split(':', 2).join(':')).join('\n')
  const message = `${DATE_MARK} is still to be filled in:\n${places}`
  if (expectedTag) throw new Error(message)
  console.warn(`WARNING: ${message}`)
}

console.log(`Release version verified: ${packageVersion}${expectedTag ? ` (${expectedTag})` : ''}`)
