# making a 3D model in SolidCraft (Korean UI): walls as boxes, export STL
when: SolidCraft|solidcraft|3D|3d|입체|STL|stl|STEP|step
1. Read the plan (large or detailed drawings: the read_plan skill first): every wall piece as corner x0,y0 and size L (along x) x W (along y), plus the height. Note them; never change numbers.
   MASS MODEL (only the building volume, no walls): the piece list comes from the read_plan skill (plan_tools: boxes, overlay, add_floor ->
   pieces.json). Do NOT write calc.py for it; skip the calculation part below and go to step 2. One box per printed line,
   Z = height of the floors below (set_ui Z = <z0> too; the Z stays 0 only for one-floor models). Each floor has its own list.
   Outlines with more than 4 corners: each outer segment is its own piece (like partitions), overlapping at corners.
   COMPUTE, DON'T GUESS: when the drawing gives coordinates (corners, wall spans, door spans), first run python as a calculator:
   put the outline corners, every wall (start, end, thickness) and every door span into lists, cut each wall into pieces around
   its doors, and print one exact line per piece (length, width, x0, y0). Then type exactly that printed output into the app on screen,
   and use the same list for the final check. Never do this splitting in your head.
   Compute the list ONCE, keep it in your notes/plan and reuse it; never ask for it to be computed again while typing.
   Do the computing in ONE python step: write a script D:\freefall\work\calc.py that computes the pieces, saves pieces.json and
   pieces.png, and prints a short summary (PIECES <n>, then one line per check: CHECK <name> ok|FAIL, then the piece lines).
   Run it once. If the summary is printed, the computing is done: do not run or edit it again unless a CHECK line says FAIL.
   CHECK THE COMPUTED LIST BEFORE BUILDING: the same python run must also (1) draw every piece with PIL to a PNG
   (e.g. D:\freefall\work\pieces.png, same orientation as the drawing, with the coordinate numbers written on it) and
   (2) print simple checks: the outer walls touch the outline corners (min x = 0, max x = W, min y = 0, max y = H, the L-corners),
   every partition has exactly the door gaps listed in the drawing, the number of pieces per wall line, and that the outline is
   CLOSED: at every outline corner, including inside (reflex) corners of an L or notch, the t x t corner square must be covered by
   some piece (if not, extend one of the two meeting walls by t). Also check there are no duplicate pieces.
   DOORS PER WALL: tie each door to its own wall (a door "x=X0 벽 y A~B" belongs only to the wall at x=X0 and runs along y).
   For every wall, the number of gaps must equal the number of doors listed for that wall, and each gap must equal its door's
   interval along that wall's own axis; a door of another wall must never cut this one. Print CHECK doors_<wall> ok|FAIL.
   Then see the drawing and see pieces.png and compare them wall by wall; fix the list until they match. Build only after
   that, and report the evidence (e.g. "겹쳐 보니 같음, 바깥 꼭짓점 6개 일치, 문 6개 보임").

   Count the pieces before building: N outer corners give N outer segments, plus every partition split by its doors
   (pieces = doors + 1). Build exactly that many; check the count again at the end.
2. Do the work ON SCREEN in SolidCraft (the user wants to watch it): the box form below comes first.
   If SolidCraft is already open: focus SolidCraft. If not: open D:\freefall\solidcraft\solidcraft-0.68.0-windows-x64-portable\solidcraft.exe
   (portable app, not in the Start menu). Never use a CAD web page or another app instead. On its start page (시작) press key escape (or click 새 설계 · 밀리미터). If a usage-stats note shows [설정][확인],
   close it with its small x, not with 확인.
3. Before every key s: press key escape, then click once in the empty 3D view, so the s does not go into a form field
   (typing s into a field gives errors like "unknown parameter sbox"). Or click the 명령 검색 box at the top right instead.
4. One box per wall piece, one box at a time, but go through ALL the boxes in one run without handing back after each:
   for each piece in the computed list:
   a) Open a clean form WITHOUT clicking the 3D view (a view click picks a point and the form then has no X/Y/Z):
      key escape / key escape / key s / type "box" / key enter. The form opens with X, Y, Z edits at 0 mm.
      If it shows a read-only 위치 instead of X/Y/Z, click_ui 대신 원점에 배치 to get the X/Y/Z edits back. (위치 cannot be typed into.)
   b) Then write the whole box in ONE reply, one line each (this takes about 10 s for the whole box):
      click_ui 작업 / click_ui 새 바디 / set_ui 길이 = <L> / set_ui 너비 = <W> / set_ui 높이 = <height> / set_ui X = <x0> / set_ui Y = <y0> /
      click_ui 확인 / ui 기록 마커
      Each set_ui line is ONE command (it clicks the field, selects all and types): never split it into click_ui / ctrl+a / type.
      Each set_ui answers with a read-back, e.g. "set Edit '길이' = 6000 → 6000" (ok) or "… → 150 mm (MISMATCH)".
      Re-set ONLY the fields marked MISMATCH (or "could not read back"), then click_ui 확인. No separate ui check is needed,
      except for the FIRST piece of the goal: there run ui 길이 너비 높이 X Y once before 확인 and compare the Edit values.
      If a set_ui answers "no UI element named …", the form is closed: open it again (step a) and redo this piece.
      (작업 first: the form often reopens as 잘라내기 = cut; its options are named buttons 새 바디, 접합, 잘라내기, 교차, 새 구성 요소.
       Z stays 0; plain numbers are mm.)
   c) VERIFY: the 기록 마커 x must be larger than before this box, and a new wall should show in the 3D view.
      (The browser panel shows bodies only as "솔리드 바디" without numbers and only a few rows fit, so do not count with ui 바디.)
      If the marker did not move, the box was not made: run ui 작업 / ui 위치 to see the form state, fix it, and redo the box.
      NEVER press ctrl+z because a count looks low. Undo only when the screen shows a wrong body (wrong size or place), one step only.
      Inside the loop never run a full ui (it lists ~100 elements and costs ~10 s); only filtered ones (ui 작업, ui 기록 마커).
      Report what you saw, e.g. "기록 마커 x 412→431, 새 벽 보임".
   Go straight on to the next piece. Hand back only when a box fails twice, or when all pieces are done.
   The exact recipe for one box, all in one reply:
      key escape / key escape / key s / type "box" / key enter / click_ui 작업 / click_ui 새 바디 / set_ui 길이 = <L> /
      set_ui 너비 = <W> / set_ui 높이 = <H> / set_ui X = <x0> / set_ui Y = <y0> / click_ui 확인 / ui 기록 마커
   No full ui inside the loop, no ctrl+z, no clicks in the 3D view.
   BASELINE: before the first box of this goal, read ui 기록 마커 once and note its x as the baseline. Read the element whose name
   starts with "기록 마커:" (not the panel named just "기록"). Its x can grow past 1000 when the timeline scrolls; still compare steps. A design that was just
   opened (start page, new design) has NO pieces yet: start at piece 1. Skip pieces only when the marker has moved from THIS
   baseline by that many steps in this goal; never guess existing pieces from an absolute marker position.
5. After all boxes: the marker must have moved exactly N steps from the baseline (N = number of pieces); say the numbers
   ("기록 마커 167 → 525, 19칸 이동"). key end (fit view), look at the whole model and compare it with the drawing wall by wall.
   Do not export before that evidence.
   After export, python must read the STL and compare: bounding box = W x H x height of the drawing, and enough triangles for N boxes
   (12 per box). If the size or count is short, find the missing pieces, build them, and export again once.
6. Export: key escape, key s, type "stl", key enter -> form 메시로 저장. Click "Select all bodies" (otherwise only the last body is saved),
   click 저장, then in the Windows save dialog type the full path (e.g. D:\folder\house.stl) and key enter.
   Check the file once with python (exists, size). Export only once.
6b. Self-check before you call it done: list the walls you can see in the drawing image one by one (position and length) next to
   the boxes you made, in the same order. Every wall in the image needs a box at the same x, y with the same size; add any that is
   missing or wrong, then export again once. Then the job is done: do not repeat the file check.
7. Real shortcuts: s = command search, end = fit view, escape = close/back. Do not guess others.
8. Only if the on-screen box form has failed twice: with python write a JSON list
   [{"command": "solid.box", "params": {"length": L, "width": W, "height": H, "corner": [x0, y0, 0]}}, ...,
    {"command": "file.export", "params": {"path": "<full path>.stl"}}]
   and run it with the absolute paths: D:\freefall\solidcraft\solidcraft-0.68.0-windows-x64-portable\solidcraft-cli.exe run <json>
   (do not search the disks for it), with the export path absolute (e.g. D:\folder\house.stl); print the cli's stdout and stderr,
   then check the STL file and the box count. After that, show it ON SCREEN: in SolidCraft key s, type "import" (or "열기"), key enter,
   open the STL you made, key end (fit view), and look that all walls are there (ui 바디 / the 3D view) before you call it done.
9. A small message box with one button (확인/OK) or a not-found message: press key enter (or key escape); do not click small buttons.
10. RESUME, NEVER REPEAT: before drawing, check which pieces already exist (the command history, the screen, the history marker).
    After a hand-back or a new instruction, continue from the first missing piece; never start again from piece 1.
