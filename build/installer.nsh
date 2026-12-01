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
