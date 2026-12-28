; Builds LocalCoder-Setup.exe.  Run in this folder:  makensis setup.nsi
Unicode true
Target amd64-unicode                   ; so that it starts the 64-bit PowerShell
!include MUI2.nsh
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\LocalCoder"
Name "Local Coder"
!ifndef OUT
  !define OUT "LocalCoder-Setup.exe"
!endif
OutFile "${OUT}"
RequestExecutionLevel user              ; installs for this Windows user only
InstallDir "$LOCALAPPDATA\LocalCoder"   ; fixed, so that uninstalling can never remove another folder
SetCompressor /SOLID lzma
ShowInstDetails show
BrandingText "Local Coder"

!define MUI_ICON "${NSISDIR}/Contrib/Graphics/Icons/modern-install-blue.ico"
!define MUI_UNICON "${NSISDIR}/Contrib/Graphics/Icons/modern-uninstall-blue.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TEXT "This installs Local Coder, your own AI coding bot, for this Windows user.$\r$\n$\r$\nWhat it needs, such as Python and the engine that runs the AI model, is installed quietly in the background. HOW-TO-INSTALL.txt lists it.$\r$\n$\r$\nYou need internet during the installation. After that it works offline.$\r$\n$\r$\nIf Local Coder is running, it is turned off first."
!insertmacro MUI_PAGE_WELCOME
!define MUI_COMPONENTSPAGE_SMALLDESC
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Start Local Coder now"
!define MUI_FINISHPAGE_RUN_FUNCTION Start
!define MUI_FINISHPAGE_TEXT "Local Coder is in your Start menu and on your desktop.$\r$\n$\r$\nYour projects go in Documents, in the folder Local Coder."
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Var Parts
!macro WriteKey name value
  WriteRegStr HKCU "${KEY}" "${name}" "${value}"
!macroend

Section "Local Coder (required)" Main
  SectionIn RO
  SetOutPath "$INSTDIR"
  File /r /x __pycache__ /x .git /x .github /x .gitattributes /x .gitignore /x got /x setup /x install.bat /x install.sh /x start.sh ..\*
  WriteUninstaller "$INSTDIR\uninstall.exe"
  !insertmacro WriteKey "DisplayName" "Local Coder"
  !insertmacro WriteKey "Publisher" "Local Coder"
  !insertmacro WriteKey "InstallLocation" "$INSTDIR"
  !insertmacro WriteKey "DisplayIcon" "$INSTDIR\uninstall.exe"
  !insertmacro WriteKey "UninstallString" '$\"$INSTDIR\uninstall.exe$\"'
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
SectionEnd
Section "Use less graphics memory" Tune
  StrCpy $Parts "$Parts tune"
SectionEnd
Section "3D studio (about 1.5 GB)" Studio
  AddSize 1500000
  StrCpy $Parts "$Parts studio"
SectionEnd
Section "AI model for this PC (up to 18 GB)" Model
  AddSize 18000000
  StrCpy $Parts "$Parts model"
SectionEnd
Section "-Set up"
  DetailPrint "Setting up. This takes a while; you can keep using the PC."
  nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\install.ps1" -Target "$INSTDIR" -Parts "app$Parts"'
  Pop $0
  StrCpy $1 "See setup-log.txt in $INSTDIR."
  ClearErrors
  FileOpen $2 "$INSTDIR\setup-problem.txt" r
  ${IfNot} ${Errors}
    FileRead $2 $1
    FileClose $2
  ${EndIf}
  ${If} $0 == 2
    MessageBox MB_ICONINFORMATION|MB_OK "Local Coder is installed, but one part is missing.$\r$\n$\r$\n$1" /SD IDOK
    StrCpy $0 0
  ${EndIf}
  ${If} $0 != 0
    MessageBox MB_ICONEXCLAMATION|MB_OK "Local Coder is not ready yet.$\r$\n$\r$\n$1$\r$\n$\r$\nFix that and run this setup again. HOW-TO-INSTALL.txt has help for common problems." /SD IDOK
    Abort "Not finished. Run this setup again after fixing the problem."
  ${EndIf}
SectionEnd

Function Start
  ExecShell "" "$SMPROGRAMS\Local Coder.lnk"
FunctionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${Main} "The program and what it needs to run."
  !insertmacro MUI_DESCRIPTION_TEXT ${Tune} "Recommended. Lets the AI model remember more on the same graphics card."
  !insertmacro MUI_DESCRIPTION_TEXT ${Studio} "3D models and STL files, landscapes, pictures and physics. Can also be added later in Settings."
  !insertmacro MUI_DESCRIPTION_TEXT ${Model} "Picks the best model for your hardware. The bot needs at least one model to work."
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
  IfFileExists "$INSTDIR\coder.py" +2
    Abort "Local Coder is not in this folder."
  Delete "$SMPROGRAMS\Local Coder.lnk"
  Delete "$DESKTOP\Local Coder.lnk"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "${KEY}"
  IfFileExists "$PROFILE\.local-coder\*.*" 0 done
  MessageBox MB_YESNO|MB_ICONQUESTION "Keep your settings, backups, plug-ins and the 3D studio?" /SD IDYES IDYES done
  RMDir /r "$PROFILE\.local-coder"
  done:
  DetailPrint "Your projects, Python, Ollama and its models are still there."
SectionEnd
