Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
pywExe = fso.BuildPath(scriptDir, ".venv\Scripts\pythonw.exe")
monitorPy = fso.BuildPath(scriptDir, "monitor_ui.py")
If Not fso.FileExists(pywExe) Then
    MsgBox "Virtual environment not found. Please run install.ps1 first:" & vbCrLf & pywExe, vbExclamation, "lceda-mcp-bridge"
    WScript.Quit 1
End If
WshShell.CurrentDirectory = scriptDir
WshShell.Run """" & pywExe & """ """ & monitorPy & """", 0, False
