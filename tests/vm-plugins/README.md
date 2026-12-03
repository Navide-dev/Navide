# VM acceptance probe plugins

Test-only third-party plugins for the 0.2.53 VM round. Each probe declares one
capability; one Go backend (`probe/`) and one view (`view/`) serve them all.
They are never published.

```bash
node tests/vm-plugins/build.mjs --target linux-arm64,win32-arm64,darwin-arm64
python3 tests/vm-plugins/selftest.py tests/vm-plugins/dist/darwin-arm64/bin-probe
```

How to run the round, what each item checks and which steps are manual:
[docs/en-US/vm-plugin-acceptance.md](../../docs/en-US/vm-plugin-acceptance.md).
