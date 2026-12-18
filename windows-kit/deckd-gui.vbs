' deckd silent GUI launcher: opens the deckd app manager without a console.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir
sh.Run """" & dir & "\python\pythonw.exe"" """ & dir & "\deck_gui.py""", 1, False
