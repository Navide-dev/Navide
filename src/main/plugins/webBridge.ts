import type { JsonValue } from '../../../packages/plugin-contracts/src/index'
import { PlansBridgeError } from './plansBridge'
import { WebViewError, type PluginWebViewRegistry } from './pluginWebViews'
import { validateWebBridgeRequest, type WebAgentCaller, type WebViewInfo, type WebViewState } from './webCapability'

/** What the agent may see of a view: a user-owned Space shows that it exists
 *  and who controls it, never where the user is or what the page is called. */
function agentView(view: WebViewInfo): WebViewInfo {
  if (view.owner === 'user') {
    const { note: _note, dialog: _dialog, ...rest } = view
    return { ...rest, url: '', title: '' }
  }
  // Taken over: where the user went and what the page asks are not the agent's.
  if (view.control === 'user') {
    const { dialog: _dialog, ...rest } = view
    return { ...rest, url: '', title: '' }
  }
  return view
}

/** After a vault fill the page's own strings (URL, title, dialog text) could
 *  carry the password back: the agent sees that a dialog is open, not what
 *  it says. */
function filledView(view: WebViewInfo): WebViewInfo {
  const { dialog, ...rest } = view
  return { ...rest, url: '', title: '', ...(dialog === undefined ? {} : { dialog: { type: dialog.type, message: '' } }) }
}

const NO_PANE: WebAgentCaller = { paneId: null, workspace: null }

/** The credential vault (webCredentialService.ts), as the bridge reaches it. */
export interface WebCredentialBridge {
  list(context: { plugin: { id: string; name: string }; viewId: string; caller: WebAgentCaller | undefined }): unknown
  request(context: { plugin: { id: string; name: string }; viewId: string; caller: WebAgentCaller | undefined }): Promise<unknown>
  fill(context: { plugin: { id: string; name: string }; viewId: string; caller: WebAgentCaller | undefined }, handle: string): Promise<unknown>
}

/** The credential vault is Navide Browser's alone: no other package opens
 *  its dialog or asks to fill a sign-in. */
export const WEB_CREDENTIAL_PLUGIN = 'navide.browser'
const CREDENTIAL_OPERATIONS: ReadonlySet<string> = new Set(['credentials', 'requestCredential', 'fillCredential'])

/** The native backend's `web` Bridge port. `pluginId` is the Host-authenticated
 *  backend binding's, never an argument; the registry keeps the backend inside
 *  that plugin's views and refuses `cdp` while the user owns or controls one.
 *  `caller` is the pane behind the call: it reaches the views it created and
 *  the ones the user owns or handed to agents, never another pane's. */
export async function dispatchWebBridge(
  registry: PluginWebViewRegistry,
  pluginId: string,
  operation: string,
  args: JsonValue,
  caller: WebAgentCaller = NO_PANE,
  credentials?: WebCredentialBridge,
): Promise<JsonValue> {
  if (!validateWebBridgeRequest(operation, args)) throw new PlansBridgeError('INVALID_ARGUMENT')
  if (CREDENTIAL_OPERATIONS.has(operation) && (pluginId !== WEB_CREDENTIAL_PLUGIN || credentials === undefined)) {
    throw new PlansBridgeError('CAPABILITY_DENIED', 'The credential vault is not available to this package.')
  }
  try {
    switch (operation) {
      case 'list':
        return {
          views: registry.list(pluginId, caller)
            .map(view => (registry.credentialFilled(pluginId, view.viewId) ? filledView(agentView(view)) : agentView(view))),
        } as unknown as JsonValue
      case 'create':
        return registry.create(pluginId, {
          space: String(args.space),
          ...(typeof args.url === 'string' ? { url: args.url } : {}),
        }, 'agent', caller)
      case 'close':
        registry.close(pluginId, String(args.viewId), true, caller)
        return { ok: true }
      case 'cdp': {
        const params = args.params as Record<string, unknown> | undefined
        const result = await registry.cdp(pluginId, String(args.viewId), String(args.method), params, caller)
        return { result: (result ?? null) as JsonValue }
      }
      case 'setState':
        registry.setState(
          pluginId,
          String(args.viewId),
          args.state as WebViewState,
          typeof args.note === 'string' ? args.note : undefined,
          caller,
        )
        return { ok: true }
      case 'credentials':
      case 'requestCredential':
      case 'fillCredential': {
        const context = { plugin: { id: pluginId, name: pluginId }, viewId: String(args.viewId), caller }
        const result = operation === 'credentials'
          ? credentials!.list(context)
          : operation === 'requestCredential'
            ? await credentials!.request(context)
            : await credentials!.fill(context, String(args.handle))
        return result as JsonValue
      }
    }
  } catch (error) {
    if (!(error instanceof WebViewError)) throw error
    if (error.code === 'USER_IN_CONTROL') {
      throw new PlansBridgeError('USER_IN_CONTROL', undefined, { reason: error.reason ?? 'user-owned' })
    }
    if (error.code === 'CDP_ERROR') {
      throw new PlansBridgeError('CDP_ERROR', undefined, { message: error.message })
    }
    throw new PlansBridgeError(error.code)
  }
  throw new PlansBridgeError('METHOD_NOT_FOUND')
}
