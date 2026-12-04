import type { BackendBridgePort } from './plansBridge'
import type { PluginSystemNamespace } from './pluginManifestV2'

/**
 * The first-party Navide plugins whose package backend the Host launches
 * itself, outside the third-party admission gate (pluginThirdPartyBackends.ts):
 * no global "third-party native backends" switch, no per-version consent and
 * no OS sandbox requirement, so they also run on Windows.
 *
 * Membership is by source, not by a list of ids (G8, Navide 0.2.53+): the
 * package's id is in the reserved `navide.*` namespace and the Official
 * Registry installed it or the App bundle carries it
 * ({@link isNavideFirstPartyPackage}, the G9 rule). Every `navide.*` id is
 * reserved (isReservedPluginId), so only App-bundled or official-registry
 * packages can carry one; a look-alike such as `acme.browser` stays
 * third-party, and so does a `navide.*` package from a local source. A
 * third-party package may ask for the same exemption (`backend.sandbox:
 * "none"`); it is disclosed that it asked and still runs in the sandbox.
 *
 * Plans keeps its own launch spec (plansBackendActivation: allowlists from
 * its manifest, legacy tables when it declares none) and its own agent route.
 */
export const FIRST_PARTY_PLANS_PLUGIN_ID = 'navide.plans'

/** The bridge port each system permission opens to a first-party backend
 *  other than Plans: the port is approved only when the manifest declares the
 *  matching permission. */
export const FIRST_PARTY_PORT_NAMESPACE: Readonly<Partial<Record<BackendBridgePort, PluginSystemNamespace>>> =
  Object.freeze({
    filesystem: 'fs',
    web: 'web',
  })

/** Whether a backend is routed to the first-party launch path: its id is in
 *  the reserved `navide.*` namespace. Only App-bundled or official-registry
 *  packages can carry such an id (isReservedPluginId). The launch path itself
 *  also requires the source ({@link isFirstPartyAgentToolActivation}): a
 *  `navide.*` package from any other source gets no launch spec at all, as
 *  before. */
export function isFirstPartyBackendPlugin(pluginId: string): boolean {
  return pluginId.startsWith('navide.')
}

/** First-party backends that serve agent tools through PluginAgentToolsHost
 *  (every first-party backend except Plans). */
export function isFirstPartyAgentToolPlugin(pluginId: string): boolean {
  return pluginId !== FIRST_PARTY_PLANS_PLUGIN_ID && isFirstPartyBackendPlugin(pluginId)
}

/** One package of a first-party backend other than Plans: its id is in the
 *  `navide.*` namespace and the Official Registry installed it or the Host
 *  loaded it from the App's factory resources. The id alone is not enough: a
 *  package with any other provenance (a developer folder included) or a local
 *  source never gets the first-party exemption, whatever the install-time
 *  checks did. */
export function isFirstPartyAgentToolActivation(activation: {
  pluginId: string
  provenance?: string
  source?: string
}): boolean {
  return isFirstPartyAgentToolPlugin(activation.pluginId) && isNavideFirstPartyPackage(activation)
}

/** One package Navide itself ships: its id is in the reserved `navide.*`
 *  namespace and the Official Registry installed it or the Host loaded it
 *  from the App's factory resources. Both must hold: a `navide.*` package
 *  from a local source, or a non-`navide.*` package from the Official
 *  Registry, is not Navide's own. Decides the "[bundled Navide plugin" agent
 *  tool label and the sandbox exemption. */
export function isNavideFirstPartyPackage(activation: {
  pluginId: string
  provenance?: string
  source?: string
}): boolean {
  return activation.pluginId.startsWith('navide.') &&
    (activation.provenance === 'official-registry' || activation.provenance === 'factory-bundled') &&
    activation.source !== 'local-unsigned' &&
    activation.source !== 'local-signed'
}
