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
;
; A per-machine update needs admin rights, and the install section would ask
; for them only after the app has quit; when nobody answers the UAC prompt it
; times out (1223) and the app stays closed. So an updating, unelevated run of
; a per-machine installation elevates here instead: the elevated inner
; instance runs this macro again as admin and installs silently, the outer one
; just quits; on a cancel or any other failure the outer one starts the
; installed app again from its registered location, so the old version comes
; back, and quits before anything is touched.
!macro customInit
  ${if} ${isUpdated}
    ${if} $hasPerMachineInstallation == "1"
    ${andIfNot} ${UAC_IsAdmin}
      !insertmacro UAC_RunElevated
      ${if} $0 == 0
      ${andIf} $1 == 1
        Quit
      ${endIf}
      ReadRegStr $INSTDIR HKLM "${INSTALL_REGISTRY_KEY}" InstallLocation
      ExecShell "open" "$INSTDIR\${APP_EXECUTABLE_FILENAME}"
      Quit
    ${endIf}
    SetSilent silent
  ${endIf}
!macroend

; A per-machine installation of the arm64 app must go to Program Files, not
; Program Files (x86): see installerArm64PerMachine.nsh. customWelcomePage is
; the first hook the installer (not the uninstaller) inserts after
; multiUser.nsh and before anything inserts setInstallModePerAllUsers; it adds
; no page. An installer with the x64 app is left as electron-builder makes it.
!define NAVIDE_INSTALLER_NSH_DIR "${__FILEDIR__}"
!macro customWelcomePage
  !ifdef APP_ARM64
    !ifndef APP_64
      !include "${NAVIDE_INSTALLER_NSH_DIR}\installerArm64PerMachine.nsh"
    !endif
  !endif
!macroend
