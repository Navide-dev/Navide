import { contextBridge, ipcRenderer } from 'electron'
import type { CredentialPromptBridge, CredentialPromptInit } from '../shared/credentialPrompt'

const bridge: CredentialPromptBridge = {
  ready(listener) {
    ipcRenderer.once('credential-prompt:init', (_event, init: CredentialPromptInit) => listener(init))
    ipcRenderer.send('credential-prompt:ready')
  },
  submit: (promptId, submission) => ipcRenderer.send('credential-prompt:submit', promptId, submission),
  cancel: promptId => ipcRenderer.send('credential-prompt:cancel', promptId),
}
contextBridge.exposeInMainWorld('navideCredentialPrompt', bridge)
