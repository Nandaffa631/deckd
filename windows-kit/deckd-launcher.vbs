' deckd silent launcher: starts the deckd daemon with no console window.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir
sh.Run """" & dir & "\python\pythonw.exe"" """ & dir & "\deck.py""", 0, False
