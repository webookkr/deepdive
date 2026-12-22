# saving or opening a file at a given path (Save As / Open dialogs, Notepad, Office, HWP)
when: 저장|save|다른 이름|경로|\.txt|\.hwp|\.docx|\.xlsx|\.pdf
1. Press the app's save key (ctrl+s, or ctrl+shift+s for Save As), then `wait 1` and `look` so the dialog is on screen.
2. Press `key alt+n` to jump to the File name box, then `key ctrl+a` and type the WHOLE path with single backslashes, e.g. `type "D:\folder\name.txt"`, then `key enter`.
3. The address bar at the top (ctrl+l) takes folders only; a file path there gives an error.
4. If "replace?" appears, press `key alt+y` (or click 예/Yes) only when the user asked to overwrite.
5. When the dialog fights you twice, write the file directly instead: python with open(path, "w", encoding="utf-8").
