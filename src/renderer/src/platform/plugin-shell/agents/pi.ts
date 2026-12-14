/** Pi — per-vendor agent spec (see types.ts; assembled by index.ts). */

import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'pi',
  label: 'Pi',
  defaultCommand: 'pi',
  // Like claude, pi warns and continues on an unknown level rather than
  // failing, so the vocabulary is checked before launch. pi also accepts
  // `provider/id:<thinking>` in --model; the flag is used instead so the two
  // arguments stay independent.
  modelArgs: (m) => `--model ${m}`,
  effortArgs: (e) => `--thinking ${e}`,
  knownEfforts: ['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'],
  // no skipPermissionFlag: pi has no permission system at all
  // (bash/edit tools execute directly, nothing to bypass)
  // Its one wait on the user is the project-trust menu at launch, drawn when
  // the folder holds .pi settings, extensions or skills (or a .agents/skills
  // above it) and no answer is stored yet. Captured from a real pane (pi
  // 0.84.0):
  //   Trust project folder?
  //   <folder>
  //   This allows pi to load .pi settings and resources, install missing
  //   project packages, and execute project extensions.
  //   → Trust
  //     Trust parent folder (<parent>)
  //     Trust (this session only)
  //     Do not trust
  //     Do not trust (this session only)
  //   ↑↓ navigate  enter select  escape/ctrl+c cancel
  // Anchored on the "→" cursor row and the help line under it, which prose
  // quoting the menu does not draw. `ask_question` in
  // pi's docs is an extension's tool, not a built-in one.
  awaitingInput: {
    pattern: /Trust project folder\? .{1,1200}?→ (?:Trust|Do not trust)\b.{0,600}?↑↓ navigate enter select escape\/ctrl\+c cancel/,
  },
  // "Trust" and "Trust parent folder" are stored in ~/.pi/agent/trust.json and
  // hold for every later launch; "(this session only)" holds for this run,
  // and a refusal, stored or not, allows nothing.
  optionScopes: (options) =>
    options.map((o) =>
      /^Trust(?: parent folder\b.*)?$/.test(o)
        ? 'permanent'
        : /^(?:Trust \(this session only\)|Do not trust(?: \(this session only\))?)$/.test(o)
          ? 'once'
          : null,
    ),
  // Creates a NEW session when the id doesn't exist, resumes when it does.
  resumeArgs: (id) => `--session-id ${id}`,
  needsSessionMarker: true,
  turnEndInferredFromSilence: true,
  resumeCommandPattern: /^pi\s+--session-id\s+\S+/,
  supportsRebuild: true,
  // Restore-pin self-heals: `pi --session-id <id>` is documented as "Use exact
  // project session ID, creating it if missing", so a pin that never gets
  // replaced still resumes/claims a real session instead of dead-ending.
  supportsRestorePin: true,
  hint: 'generalist',
  // Quota failover: pi.py reports OpenRouter credits with usage/limit; a
  // null limit is an uncapped pool and says nothing about headroom.
  quotaSemantics: { hard: ['credits'], required: ['credits'] },
} as const satisfies AgentSpec
