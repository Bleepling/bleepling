Option Explicit
Dim shell, fso, base, env, scripts, python, cmd, quote
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
Set env = shell.Environment("PROCESS")
base = fso.GetParentFolderName(WScript.ScriptFullName)
scripts = fso.BuildPath(base, ".venv\Scripts")
python = fso.BuildPath(scripts, "pythonw.exe")
quote = Chr(34)
shell.CurrentDirectory = base
env("PYTHONPATH") = fso.BuildPath(base, "src") & ";" & env("PYTHONPATH")
If fso.FileExists(python) Then
    env("PATH") = scripts & ";" & env("PATH")
    cmd = quote & python & quote
Else
    cmd = "pythonw.exe"
End If
On Error Resume Next
shell.Run cmd & " -m bleepling.app", 1, False
If Err.Number <> 0 Then
    Err.Clear
    shell.Run "pyw.exe -3 -m bleepling.app", 1, False
    If Err.Number <> 0 Then MsgBox "Windows-Python zum Starten von Bleepling fehlt. Bitte die Python-Installation kontrollieren.", vbExclamation, "Bleepling"
End If
