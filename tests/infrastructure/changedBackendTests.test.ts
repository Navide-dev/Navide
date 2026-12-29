import { execFileSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { importsOf, moduleOf, nearestBase, parseArgs, pickBase, selectTests } from '../../scripts/changed-backend-tests.mjs'

const fixture: Record<string, string> = {
  'backend/agent_team_backend/__init__.py': '',
  'backend/agent_team_backend/alpha.py': 'import os\n',
  'backend/agent_team_backend/pkg/__init__.py': 'from . import beta\n',
  'backend/agent_team_backend/pkg/beta.py': 'from ..alpha import thing\n',
  'backend/tests/conftest.py': 'import pytest\n',
  'backend/tests/helpers.py': '',
  'backend/tests/test_alpha.py': 'from agent_team_backend import alpha\n',
  'backend/tests/test_beta.py': 'from agent_team_backend.pkg.beta import (\n    run,  # used below\n    stop,\n)\n',
  'backend/tests/test_patch.py': 'def test(m):\n    m.setattr("agent_team_backend.alpha.thing", 1)\n',
  'backend/tests/test_reads_ui.py': 'SEED = ROOT / "src" / "renderer" / "seed.ts"\n',
  'backend/tests/test_unrelated.py': 'import json\n',
  'src/renderer/seed.ts': '',
  'src/renderer/App.vue': '',
}
const repo = { files: Object.keys(fixture), read: (path: string) => fixture[path] }

describe('changed backend test selection', () => {
  it('names backend modules and packages', () => {
    expect(moduleOf('backend/agent_team_backend/pkg/beta.py')).toBe('agent_team_backend.pkg.beta')
    expect(moduleOf('backend/agent_team_backend/pkg/__init__.py')).toBe('agent_team_backend.pkg')
    expect(moduleOf('backend/tests/test_alpha.py')).toBeNull()
    expect(moduleOf('src/main/index.ts')).toBeNull()
  })

  it('reads absolute, relative and multi-line imports', () => {
    expect([...importsOf(fixture['backend/agent_team_backend/pkg/beta.py'], 'agent_team_backend.pkg.beta', false)])
      .toEqual(['agent_team_backend.alpha', 'agent_team_backend.alpha.thing'])
    expect([...importsOf(fixture['backend/agent_team_backend/pkg/__init__.py'], 'agent_team_backend.pkg', true)])
      .toEqual(['agent_team_backend.pkg', 'agent_team_backend.pkg.beta'])
    expect([...importsOf(fixture['backend/tests/test_beta.py'], '', false)])
      .toEqual(['agent_team_backend.pkg.beta', 'agent_team_backend.pkg.beta.run', 'agent_team_backend.pkg.beta.stop'])
  })

  it('selects a changed test file itself', () => {
    expect(selectTests(['backend/tests/test_unrelated.py'], repo)).toEqual(['backend/tests/test_unrelated.py'])
  })

  it('selects the tests that import or patch a changed module', () => {
    expect(selectTests(['backend/agent_team_backend/alpha.py'], repo))
      .toEqual(['backend/tests/test_alpha.py', 'backend/tests/test_patch.py'])
    expect(selectTests(['backend/agent_team_backend/pkg/beta.py'], repo)).toEqual(['backend/tests/test_beta.py'])
  })

  it('counts a changed package for the submodules imported from it', () => {
    expect(selectTests(['backend/agent_team_backend/pkg/__init__.py'], repo)).toEqual(['backend/tests/test_beta.py'])
  })

  it('selects the tests that name a changed non-backend file', () => {
    expect(selectTests(['src/renderer/seed.ts'], repo)).toEqual(['backend/tests/test_reads_ui.py'])
    expect(selectTests(['src/renderer/App.vue'], repo)).toEqual([])
  })

  it.each([
    'backend/tests/conftest.py',
    'backend/tests/helpers.py',
    'backend/tests/fixtures/data.json',
    'backend/pyproject.toml',
    'backend/uv.lock',
    'backend/agent_team_backend.spec',
  ])('runs the whole suite when %s changes', (file) => {
    expect(selectTests([file, 'backend/tests/test_alpha.py'], repo)).toEqual(['backend/tests'])
  })

  it('ignores a deleted test file', () => {
    expect(selectTests(['backend/tests/test_gone.py'], repo)).toEqual([])
  })
})

describe('the base a pre-push check compares against', () => {
  it('picks the candidate HEAD is the fewest commits ahead of', () => {
    const candidates = [
      { ref: 'origin/feat/mobile-app', ahead: 1 },
      { ref: 'origin/integration/0.2.59', ahead: 90 },
      { ref: 'origin/main', ahead: 211 },
    ]
    expect(pickBase('fix/notice-cards', candidates)).toEqual({ ref: 'origin/feat/mobile-app', ahead: 1 })
  })

  it('never picks the branch\'s own origin branch, long-lived or not', () => {
    const candidates = [
      { ref: 'origin/feat/mobile-app', ahead: 0 },
      { ref: 'origin/main', ahead: 210 },
    ]
    expect(pickBase('feat/mobile-app', candidates)).toEqual({ ref: 'origin/main', ahead: 210 })
    expect(pickBase('feat/mobile-app', [{ ref: 'origin/feat/mobile-app', ahead: 0 }])).toBeNull()
  })

  it('keeps the first candidate on a tie', () => {
    const candidates = [{ ref: 'origin/feat/a', ahead: 3 }, { ref: 'origin/feat/b', ahead: 3 }]
    expect(pickBase('HEAD', candidates)?.ref).toBe('origin/feat/a')
  })
})

// Each case runs about 15 git commands in a fresh repository: on a Windows runner that
// alone can pass the 5 s default.
describe('the base on a real branch cut from a long-lived one', { timeout: 30_000 }, () => {
  let root = ''
  afterEach(() => {
    if (root) rmSync(root, { recursive: true, force: true })
    root = ''
  })

  const git = (args: string[]) => execFileSync('git', args, { cwd: root, encoding: 'utf8' }).split('\n').filter(Boolean)
  const commit = (path: string, text: string) => {
    mkdirSync(join(root, dirname(path)), { recursive: true })
    writeFileSync(join(root, path), text)
    git(['add', path])
    git(['-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '-m', path])
  }
  // main, then a long-lived feat/long that touches backend test support (which
  // alone selects the whole suite), then a child cut from it with one test.
  const setUp = (child = 'fix/child') => {
    root = mkdtempSync(join(tmpdir(), 'navide-changed-base-'))
    git(['init', '-q', '-b', 'main'])
    commit('backend/tests/test_alpha.py', 'import json\n')
    commit('backend/tests/test_child.py', 'import json\n')
    git(['update-ref', 'refs/remotes/origin/main', 'HEAD'])
    git(['checkout', '-q', '-b', 'feat/long'])
    commit('backend/tests/conftest.py', 'import pytest\n')
    commit('backend/tests/helpers.py', 'X = 1\n')
    git(['update-ref', 'refs/remotes/origin/feat/long', 'HEAD'])
    git(['checkout', '-q', '-b', child])
    commit('backend/tests/test_child.py', 'import os\n')
  }
  const selectionSince = (base: string) => {
    const changed = git(['diff', '--name-only', '--no-renames', `${base}...HEAD`])
    return selectTests(changed, { files: git(['ls-files']), read: (path: string) => readFileSync(join(root, path), 'utf8') })
  }

  it('selects only the child branch\'s own tests', () => {
    setUp()
    expect(nearestBase(git)).toEqual({ ref: 'origin/feat/long', ahead: 1 })
    expect(selectionSince('origin/feat/long')).toEqual(['backend/tests/test_child.py'])
    // What the fixed origin/main base selected: the long-lived branch's support files too.
    expect(selectionSince('origin/main')).toEqual(['backend/tests'])
  })

  it('still compares a pushed child branch with the branch it was cut from', () => {
    // A feat/* child, so its own pushed branch is among the candidates.
    setUp('feat/child')
    git(['update-ref', 'refs/remotes/origin/feat/child', 'HEAD'])
    expect(nearestBase(git)).toEqual({ ref: 'origin/feat/long', ahead: 1 })
  })

  it('compares a pushed long-lived branch with the one before it, not with itself', () => {
    setUp()
    git(['checkout', '-q', 'feat/long'])
    expect(nearestBase(git)).toEqual({ ref: 'origin/main', ahead: 2 })
  })

  it('names main over a feat branch that sits on the same commit', () => {
    setUp()
    git(['update-ref', 'refs/remotes/origin/feat/a-copy', 'refs/remotes/origin/main'])
    git(['checkout', '-q', 'feat/long'])
    expect(nearestBase(git)).toEqual({ ref: 'origin/main', ahead: 2 })
  })
})

describe('changed backend tests arguments', () => {
  it('reads the base, --list and the pytest arguments', () => {
    expect(parseArgs([])).toEqual({ base: 'origin/main', list: false, pytestArgs: [] })
    expect(parseArgs(['main~3', '--list', '--', '-x', '--help'])).toEqual({ base: 'main~3', list: true, pytestArgs: ['-x', '--help'] })
  })

  it('answers --help with the usage and runs nothing', () => {
    for (const flag of ['--help', '-h']) expect(parseArgs([flag])).toEqual({ help: true })
  })

  it('refuses an unknown flag or a second base with the usage', () => {
    for (const argv of [['--bogus'], ['-x'], ['--list', '--lsit'], ['main', 'other']]) {
      expect(parseArgs(argv)).toEqual({ error: expect.stringContaining(argv[argv.length - 1]) })
    }
  })
})

describe('changed backend test selection on this repository', () => {
  const files = execFileSync('git', ['ls-files'], { encoding: 'utf8' }).split('\n').filter(Boolean)
  const real = { files, read: (path: string) => readFileSync(path, 'utf8') }

  it('finds the known readers of a module and of a renderer file', () => {
    expect(selectTests(['backend/agent_team_backend/prompt_skills.py'], real)).toContain('backend/tests/test_prompt_skills.py')
    expect(selectTests(['src/renderer/src/lib/promptSkillSeed.ts'], real)).toContain('backend/tests/test_prompt_skills.py')
  })

  // 0.2.27 time-shift follow-up: a changed product module selects its tests,
  // not only changed test files (the approval TTLs and confirm_by).
  it('selects the tests of changed product code the 0.2.27 time-shift run missed', () => {
    expect(selectTests(['backend/agent_team_backend/skills_approvals.py'], real)).toContain('backend/tests/test_plugin_agent_approvals.py')
    expect(selectTests(['backend/agent_team_backend/mcp_server/server.py'], real)).toContain('backend/tests/test_plan_mcp_ui_invoke.py')
  })
})

describe('changed backend tests run isolated', () => {
  it('never runs pytest outside the isolated runner, and never syncs', () => {
    const runner = readFileSync('scripts/changed-backend-tests.mjs', 'utf8')
    expect(runner).toContain("'scripts/isolated-pytest.sh'")
    expect(runner).not.toMatch(/spawnSync\(\s*'uv'/)
    const isolated = readFileSync('scripts/isolated-pytest.sh', 'utf8')
    const uvRuns = isolated.split('\n').filter((line) => line.includes('"$UV" --project'))
    expect(uvRuns.length).toBeGreaterThan(0)
    for (const line of uvRuns) expect(line).toContain('run --no-sync pytest')
    for (const guard of ['env -i', 'HOME="$SCRATCH/home"', 'PATH="$SCRATCH/bin:', '(deny process-exec (literal "/usr/bin/security"))']) {
      expect(isolated).toContain(guard)
    }
  })

  it('keeps both runners away from the user\'s own settings the same way', () => {
    const part = (path: string, from: string) => {
      const text = readFileSync(path, 'utf8')
      return text.slice(text.indexOf(from), text.indexOf('\n}\n', text.indexOf(from)))
    }
    for (const from of ['write_sandbox() {', 'check_sandbox() {', 'boxed() {', 'isolated() {']) {
      expect(part('scripts/isolated-pytest.sh', from)).toEqual(part('scripts/release-backend-tests.sh', from))
      expect(part('scripts/isolated-pytest.sh', from).length).toBeGreaterThan(40)
    }
    expect(part('scripts/isolated-pytest.sh', 'isolated() {')).toContain('AGENT_TEAM_ISOLATED_HOME=1')
  })

  it.each(['scripts/isolated-pytest.sh', 'scripts/release-backend-tests.sh'])('puts every macOS pytest run of %s in the checked sandbox', (path) => {
    const lines = readFileSync(path, 'utf8').split('\n').map((line) => line.trim()).filter((line) => !line.startsWith('#'))
    const start = lines.indexOf('if [[ "$(uname)" == "Darwin" ]]; then')
    const mac = lines.slice(start, lines.indexOf('else', start))
    const steps = mac.filter((line) => /write_sandbox|check_sandbox|pytest /.test(line))
    expect(steps.slice(0, 2)).toEqual(['write_sandbox "$SB"', 'check_sandbox'])
    expect(steps.length).toBeGreaterThan(2)
    for (const line of steps.slice(2)) expect(line).toMatch(/^boxed "\$UV" --project backend run --no-sync pytest /)
    // Nothing else starts pytest: the other branch is for systems without sandbox-exec.
    const runs = lines.filter((line) => line.includes('--no-sync pytest'))
    expect(runs.filter((line) => !line.startsWith('isolated "$UV" ')).length).toBe(steps.length - 2)
  })
})
