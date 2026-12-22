# editing 한글 (HWP, 한컴오피스 2022) documents
when: 한글\s*(?:새|문서|파일|창|프로그램|에서|로|을|2022)|hwp|한컴|보고서|회의록|문서 편집
1. Open a file ONCE: if a window titled "<파일이름>.hwp - 한글" already exists, never run open again (it pops up an
   "already open" warning): just focus it. Otherwise open <full path>.hwp (it opens in 한글). Then focus by a word of the window title ("<파일이름>.hwp - 한글"),
   e.g. focus <파일이름>, not "Hancom Office". If a start screen or popup covers the document, key escape.
   If a dialog says the document is already open, click_ui 취소 and focus the open window.
   Check the window once (title shows the file, body visible) and go on; press escape at most once, never repeatedly.
2. Find and replace all: key ctrl+h -> window 찾아 바꾸기. Fields keep the last search, so always set both:
   set_ui 찾을 내용 = <old> / set_ui 바꿀 내용 = <new> / click_ui 문서 전체 / click_ui 모두 바꾸기 / ui
   The result box text from that ui (e.g. "N번 바꾸었습니다") IS the evidence: say it, then click_ui 확인 / click_ui 닫기.
   The document body is drawn, not readable with ui: never try to verify body text with ui in 한글. If you really must check,
   key ctrl+f, find <old>: a "찾을 수 없습니다"-style box means everything was replaced. Then go straight on (e.g. save as).
3. Save under another name, keyboard only (ui, click_ui and set_ui hang in this save window; do not use them there).
   For a .hwp file choose the type BEFORE the name (a name ending in .hwp alone still saves hwpx):
   key alt+v / wait 2 / key alt+t / key alt+down / key home / key enter / key alt+n / key ctrl+a / type <full path ending .hwp> / key enter
   (alt+down opens the type list; its order is .hwp, .hwt, .hwpx, .txt, .odt.) For .hwpx skip alt+t .. enter: it is the default.
   If asked to overwrite, only say yes when the user asked for it. Plain save: key ctrl+s.
   PDF is NOT in that type list: never look for it there. Save as PDF: click_ui 파일 / wait 1 / click_ui PDF로 저장하기 / wait 1 /
   key alt+n / key ctrl+a / type <full path ending .pdf> / key enter / wait 1.
   A PDF viewer window may open in front afterwards: focus the 한글 window again before doing more there.
4. New document: key alt+n. Type text with type; new line with key enter. Type each line once: "typed" means it is in the document.
   To replace a wrong line: click in it, key home, key shift+end, then type the right text once.
   A "Hwpx" converter or helper popup is not the document: close it and go on.
5. Formatting: select the line first (key home, key shift+end), or set it before typing.
   Size and bold in one go, keyboard only (the 글자 모양 window does not answer ui). alt+n first clears all styles, so the result is
   the same whatever was on before; never use ctrl+b, it is a toggle:
   bold title: key alt+l / wait 1 / key alt+z / key ctrl+a / type <pt> / key alt+n / key alt+b / key enter
   plain body: key alt+l / wait 1 / key alt+z / key ctrl+a / type <pt> / key alt+n / key enter
   Order for a new document: title format, title text, key enter, plain body format, body text. Clearing the text does not clear the format.
6. New table: key ctrl+n, key t -> window 표 만들기: set_ui 줄 개수 = <rows> / set_ui 칸 개수 = <cols> / click_ui 만들기.
   The cursor is in the first cell. In the LAST cell do not press tab (it adds a row): key down
   leaves the table to the line below it, and only then type the text that follows the table.
   Moving in any table: key tab = next cell (goes on to the next row), key shift+tab = previous cell, key up / key down = same column.
   To fill a given cell of an existing table, go by the cell address, never by how the picture looks:
   a. ui 문자 입력  -> the status bar button. "(<letter><number>): 문자 입력" = the cell the cursor is in: letter = column (A is the first),
      number = row (1 is the header row). No brackets = the cursor is outside the table.
   b. Outside: click the body line just above the table, then key down once and read the address again, until brackets appear.
   c. Move with key up / key down (row) and key tab / key shift+tab (column), then read the address again. Go on only when it is the wanted one.
   d. key end / key shift+home / type <text>. This replaces what is in the cell, so nothing is entered twice.
   e. Read the address once more: address + the text you typed is the evidence. If you typed in a wrong cell, key ctrl+z first.
   Alignment carries on into the next lines: after a centered title, key enter then key ctrl+shift+l (left) before the body.
   (ctrl+shift+c center, ctrl+shift+l left, ctrl+shift+m justified.)
   Numbered headings: typing "<number>. " at the start of a line switches on automatic numbering, and ctrl+z does not undo it.
   Type the heading words first, then put the number in front: type <heading> / key home / type "<number>. " / key end / key enter.
   Before saving a document you wrote, look at it once: a paragraph there twice, doubled numbers or a centered body are fixed first.
7. Verify a save once with python: the file exists, its size is above 0, and for .hwp the first 4 bytes are d0cf11e0
   (hwpx starts with "PK", pdf with %PDF). That is the evidence; say it and finish. Do not open the file through COM (win32com): it raises
   permission popups and hidden 한글 windows. Do not save again when this check passed.
