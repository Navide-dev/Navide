# Third-party Files Example

> Starting a plugin? Read [Build for Navide](../../docs/en-US/build-for-navide.md):
> it runs `navide-plugin init <dir> --id <ns.name> --template vue` from the
> `plugin-packages` GitHub Release (the packages are not on npm). This
> directory is the fixture of the release smoke test described below.

This example is intentionally outside Navide's package workspace boundary. It
uses only the public `@navide/plugin-contracts`, `@navide/plugin-sdk`, and
`@navide/plugin-ui` packages. They are not on npm: `package.json` names their
`plugin-packages` GitHub Release tarballs, never a version range, so an
install never asks the npm registry for these names.

The manifest declares `fs`, so activation may call `fs.readFile`. It does not
declare `shell`, so the same activation deliberately calls `shell.run` and
records the Host's `CAPABILITY_DENIED` response.

The activation runs only in the smoke test below, which calls the exported
`plugin.activate` with an in-memory Host. Navide itself never calls a
`definePlugin` activation function, and this view never calls
`createPluginViewRuntimeClient().ready()`, so installed in Navide it would fail
the readiness check and do nothing. Treat the example as a reference for the
external build and packaging workflow; for the runtime pattern Navide executes,
see
[SDK interface](../../docs/en-US/plugin-development-v2.md#sdk-interface).

To check unreleased package sources, run the external workspace smoke test
from the Navide repository root:

```text
bun run test:run src/main/plugins/pluginExternalWorkspace.test.ts
```

The smoke test copies this example into a temporary project outside the Navide
workspace and replaces only the three unpublished public packages with local
tarballs. The test plays an external author who uses pnpm, so it needs a real
`pnpm` (10.x) on `PATH`; without one it fails with
`Executable not found in $PATH: "pnpm"`. It installs those package tarballs
from the repository's populated pnpm store with `pnpm install --offline`,
supplies the Host's already-installed
Vue peer runtime, then uses the repository's TypeScript and Vite CLI entries to
typecheck and build the external project. The smoke test does not install
TypeScript, Vite, Vue, or vue-i18n tarballs offline.

To build against the released packages, first compare the tarballs' SHA-256
with the sums in
[Build for Navide](../../docs/en-US/build-for-navide.md#1-five-minutes-to-a-running-plugin),
then run the workflow from this directory:

```text
pnpm install
pnpm run typecheck
pnpm run build
pnpm run check
pnpm run package
```
