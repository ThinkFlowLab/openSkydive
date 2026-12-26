; Hooks into the NSIS installer that Tauri builds (bundle.windows.nsis.installerHooks in tauri.conf.json).
;
; Uninstalling removes the webview's own data (EBWebView, about 30 MB in %LOCALAPPDATA%\<bundle id>), which only
; this app uses. Tauri's uninstaller removes it only when "Delete the application data" is ticked, together with
; the run logs. The in-app update runs no uninstaller, and the uninstaller gets /UPDATE only from an update, so the
; check below keeps it there. Upgrading in the installer's window with "Uninstall before installing" (the default)
; runs the uninstaller without /UPDATE, so EBWebView goes then too; the app keeps nothing in web storage, so only the
; webview's cache is lost.
;
; What stays, as docs/privacy.md and docs/local-model.md say: the run logs in %APPDATA%\<bundle id>, the PyTorch a person
; added to the app's bridge folder, and the local model's files in the Hugging Face cache.
!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $UpdateMode <> 1
    SetShellVarContext current
    Push $0
    ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "openSkydive"
    ${If} $0 == '"$INSTDIR\openskydive.exe"'
    ${OrIf} $0 == "$INSTDIR\openskydive.exe"
      DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "openSkydive"
    ${EndIf}
    Pop $0
    RMDir /r "$LOCALAPPDATA\${BUNDLEID}\EBWebView"
    RMDir "$LOCALAPPDATA\${BUNDLEID}"
  ${EndIf}
!macroend

; An update removes the bridge's own code first, so that no file of the last release stays beside the new ones. Its
; runtime stays: a person may have added PyTorch to it. Tauri checks for a running app only after this hook.
!macro NSIS_HOOK_PREINSTALL
  !insertmacro CheckIfAppIsRunning "$INSTDIR\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
  RMDir /r "$INSTDIR\bridge\openskydive_bridge"
!macroend
