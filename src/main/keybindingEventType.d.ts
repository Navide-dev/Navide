// Main has no DOM, but it reads the shared keybinding modules
// (packages/plugin-ui/src/shared/keybindings: types, parseKey, defaults) to
// review a third-party package's proposed shortcuts against the core keys
// (plugins/pluginKeybindingProposal.ts). Their renderer-only helpers name the
// DOM KeyboardEvent; this is the part of it they read. Main never creates one.
interface KeyboardEvent {
  readonly key: string
  readonly code: string
  readonly altKey: boolean
  readonly ctrlKey: boolean
  readonly metaKey: boolean
  readonly shiftKey: boolean
}
