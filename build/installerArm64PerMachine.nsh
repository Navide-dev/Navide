; Included by customWelcomePage (installer.nsh) only in an installer for arm64
; without x64. electron-builder 26 starts a new per-machine installation from
; $PROGRAMFILES and moves to $PROGRAMFILES64 only for an installer with the x64
; app (APP_64), so on Windows on ARM the arm64 app went to Program Files (x86).
; This redefines setInstallModePerAllUsers before the install-mode page, the
; install section and .onInit insert it: its 26.18.0 body, with the arm64 lines
; electron-builder added upstream (#10699, not released in 26.x). An existing
; installation still keeps the folder recorded in InstallLocation.
; tests/infrastructure/nsisArm64PerMachineFolder.test.ts holds the body to the
; installed template; drop this file once electron-builder ships the fix.
!macroundef setInstallModePerAllUsers
!macro setInstallModePerAllUsers
  StrCpy $installMode all
  SetShellVarContext all

  !ifdef BUILD_UNINSTALLER
    ${IfNot} ${UAC_IsAdmin}
      ShowWindow $HWNDPARENT ${SW_HIDE}
      !insertmacro UAC_RunElevated
      Quit
    ${endif}
  !endif

  # сheck registry for previous installation path
  ReadRegStr $perMachineInstallationFolder HKLM "${INSTALL_REGISTRY_KEY}" InstallLocation
  ${if} $perMachineInstallationFolder != ""
    StrCpy $INSTDIR $perMachineInstallationFolder
  ${else}
    StrCpy $0 "$PROGRAMFILES"
    !ifdef APP_64
      ${if} ${RunningX64}
        StrCpy $0 "$PROGRAMFILES64"
      ${endif}
    !endif
    # on Windows on ARM the installer installs the arm64 app, a 64-bit app too
    !ifdef APP_ARM64
      ${if} ${IsNativeARM64}
        StrCpy $0 "$PROGRAMFILES64"
      ${endif}
    !endif

    !ifdef MENU_FILENAME
      StrCpy $0 "$0\${MENU_FILENAME}"
    !endif

    StrCpy $INSTDIR "$0\${APP_FILENAME}"
  ${endif}

  # allow /D switch to override installation path https://github.com/electron-userland/electron-builder/issues/1551
  !insertmacro GetDParameter $R0
  ${If} $R0 != ""
    StrCpy $INSTDIR $R0
  ${endif}

!macroend
