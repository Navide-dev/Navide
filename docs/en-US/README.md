# Navide Documentation

English | [繁體中文](../zh-TW/README.md) | [日本語](../ja-JP/README.md) | [Language gateway](../README.md)

Navide is the engineering instrument for the Agent era: an AI-native software engineering environment in which one person directs multiple coding agents through creation, continuous evolution, and precise human intervention.

The root [README](../../README.md) introduces the product and current distribution. This index organizes the complete English documentation set.

## Product

| Document | Purpose |
|---|---|
| [Manifesto](manifesto.md) | The historical shift Navide responds to and the beliefs guiding the product |
| [Product vision](vision.md) | Target user, product model, ownership, operating philosophy, and definition of success |
| [Product positioning](product-positioning.md) | Category, message hierarchy, vocabulary, evidence, and public-claim boundaries |
| [Product roadmap](roadmap.md) | Directional path from today's system to a complete AI-native engineering environment |

## Use Navide

| Document | Purpose |
|---|---|
| [Getting started](getting-started.md) | Download the signed macOS build or the Windows or Linux installer, or install from source, then complete the first launch |
| [User guide](user-guide.md) | Learn workspaces, panes, pipelines, coordination, Git, history, and editor workflows |
| [Pipeline webhooks](pipeline-webhooks.md) | Start a pipeline from another system, GitHub or a form, and what that exposes |
| [Import from n8n](import-from-n8n.md) | Turn an exported n8n workflow into a pipeline: preview, credentials, external-content taint, n8n MCP |
| [Troubleshooting](troubleshooting.md) | Resolve startup, permissions, agent-session, analyzer, and token-tracking problems |

## Build for Navide

Start with the first row: it is the one page for the whole flow, and the others are the reference it links to.

| Document | Purpose |
|---|---|
| [Build for Navide](build-for-navide.md) | Start here as a plugin author: one page from `navide-plugin init` through self-checks, Developer Mode, and the Marketplace's application, Testplace, review, update and yank steps |
| [Plugin ideas](plugin-ideas.md) | The plugins Navide's team would like to see, with the capabilities each needs and what blocks it |
| [Plugin development v2](plugin-development-v2.md) | Use the public contracts, SDK, UI package, and external frontend package workflow |
| [Publishing to the Navide Marketplace](marketplace-publishing.md) | Scaffold, package, sign, and publish a plugin with `navide-plugin`, then pass review |
| [Plugin development (legacy)](plugin-development.md) | Manifest v1 notes, kept for existing plugins: build a frontend view plugin or a backend plugin, then package and sign it |

## Trust and safety

| Document | Purpose |
|---|---|
| [Privacy and data flows](privacy.md) | Understand what stays local, what may reach third parties, and where credentials are stored |
| [Security policy](../../SECURITY.md) | Understand supported security boundaries and report vulnerabilities privately |
| [Security threat model](security-threat-model.md) | The attacker positions and STRIDE table every security review is checked against |
| [Security assessments](security/README.md) | Threat assessments written before a trust boundary moves: backend network, declared executables, Windows backends, channel adapters |

## Development and maintenance

| Document | Purpose |
|---|---|
| [Contributing](../../CONTRIBUTING.md) | Set up a development environment and submit changes |
| [Architecture](architecture.md) | Understand process boundaries, state ownership, and major services |
| [Adding a CLI vendor](../adding-a-cli-vendor.md) | Add an AI coding CLI: the two spec files, registration, and the checks CI enforces |
| [CI and CLI regressions](ci-and-cli-regression.md) | Run deterministic regression suites, maintain vendor contracts, and understand native platform guarantees |
| [UI verification](ui-verification.md) | Screenshot the main window through dev web mode, isolated from the real app and screen |
| [VM plugin acceptance](vm-plugin-acceptance.md) | The probe plugins and VM round that check third-party plugin capabilities on macOS, Linux and Windows |
| [CLI integration records](cli-extension-guide.md) | Per-vendor integration records: install routes, resume syntax, session storage formats |
| [CLI vendor matrix](cli-vendor-matrix.md) | See every shipped CLI, the command it runs, and the capabilities its spec declares |
| [Glossary](glossary.md) | One term per concept: Navide plugins, Agent Assets, CLI extensions, and the words never to use bare |
| [Navide plugin agent tools and disclosure contract](plugin-agent-tools-contract.md) | The `backend.agentTools` contract: tool names, the disclosure data, Host messages and audit tables |
| [External MCP control](external-mcp-control.md) | Connect an external MCP client to control a running Navide window, and understand the security model |
| [Release guide](releases.md) | Version, package, sign, notarize, publish, and recover a release |
| [Release announcements](release-announcements.md) | Add a version's in-app What's New entry and its guided tour |

## Reference

| Document | Purpose |
|---|---|
| [Inter-CLI messaging](inter-cli-messaging.md) | Address, send, receive and troubleshoot messages between CLI agents |
| [Keyboard shortcuts](keybindings.md) | Review default keyboard commands and interaction patterns |
| [What takes effect when](apply-timing.md) | See which changes apply at once, which need a new pane or a rebuild, and what never reloads in place |
| [Editor design](editor-design.md) | Understand the current editor architecture and design direction |
| [Historical milestone record](spec.md) | Review the original implementation milestone record |
| [Changelog](../../CHANGELOG.md) | Review shipped changes by version |

## Documentation model

- `README.md` is the public English product and distribution entry point; `README.zh-TW.md` and `README.ja-JP.md` are its Traditional Chinese and Japanese counterparts.
- `docs/en-US/` is the canonical English documentation root.
- `docs/zh-TW/` and `docs/ja-JP/` mirror the localized public product and core user journey. Their indexes label English-only fallbacks explicitly.
- English documents are the source of truth for product and technical facts. Update English first, then synchronize localized counterparts in the same change.
- Vision and roadmap documents may describe intended future outcomes. README capability lists and the User Guide describe current behavior.
- Released behavior belongs in the Changelog and GitHub Releases. The roadmap is directional and does not promise dates.
- Private Project Intelligence under `.agent-team/` belongs to each user, stays local by default, and is excluded from Git; it is not a human-team synchronization layer.
