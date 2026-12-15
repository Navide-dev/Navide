; Windows Defender checks each native file of the backend the first time it is
; mapped, and the backend's imports map them one after another: the first start
; after an install or update waited ~34s on that (measured on a Windows VM).
; Start the backend's --prewarm mode now, in the background, so that check is
; done before the app needs it. ExecShell does not wait, SW_HIDE keeps the
; console window away, the mode lowers its own priority and maps nothing of
; the files' code, and a failure to start it leaves the install untouched.
!macro customInstall
  ExecShell "" "$INSTDIR\resources\bin\agent_team_backend\agent_team_backend.exe" "--prewarm" SW_HIDE
  ClearErrors
!macroend

; An update must not stop on a page. electron-updater starts the installer with
; --updated (and --force-run to relaunch), but an app that asks for a
; non-silent install leaves it without /S, and this assisted installer then
; waits on its install-mode page for a click nobody makes when the update was
; started from a chat. 0.2.56 and the first 0.2.57 build ask for exactly that,
; so the fix has to live here, in the installer they launch. customInit runs in
; .onInit after initMultiUser has read the existing installation's mode from
; the registry, which a silent run keeps (a per-machine one elevates in the
; install section); the assisted installer relaunches the app when silent and
; --force-run. A first install, started by hand without --updated, is unchanged.
!macro customInit
  ${if} ${isUpdated}
    SetSilent silent
  ${endIf}
!macroend
