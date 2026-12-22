# drawing a plan in a CAD app with a command line (CADCraft and AutoCAD-like apps)
when: CAD|캐드|CADCraft|도면|평면|치수|벽|dxf|DXF
unless: SolidCraft|solidcraft|STL|stl|입체|3D|3d
1. Read the drawing once with see <path>: outer size W x H, wall thickness t, each partition (position, direction, length, door gaps).
   Keep these numbers in your notes and use exactly them later; do not look again and again, do not change the numbers.
   COMPUTE, DON'T GUESS: when the drawing gives coordinates (corners, wall spans, door spans), first run python as a calculator:
   put the outline corners, every wall (start, end, thickness) and every door span into lists, cut each wall into pieces around
   its doors, and print one exact line per piece (RECTANG x,y then @w,h). Then type exactly that printed output into the app on screen,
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

2. Switch to the CAD app with focus <app name>. Stay in the one open drawing (no ctrl+n, no new tabs).
   Just type commands: typing goes to the command line by itself, no need to click the command bar. Units are millimetres.
3. Every wall is its own RECTANG. The FIRST corner is absolute (x,y); the SECOND corner must be written as a size with @: @width,height.
   Walls have height through thickness: in the first RECTANG type T, then the height (e.g. 2700), then the corners.
   The thickness is remembered for the next RECTANGs in the same drawing.
   First count the corners of the outer outline (the plan may list them: 바깥 꼭짓점 (x,y)…):
   - exactly 4 corners (a plain rectangle W x H): ring = outer RECTANG, T, <height>, 0,0, @W,H and inner RECTANG t,t, @W-2t,H-2t
   - more than 4 corners (L-shape, notch, any other outline): NO ring. Draw each outer wall segment as its own thin rectangle,
     like a partition: from one corner to the next, thickness t on the inner side
     (a horizontal segment from (xa,y) to (xb,y): RECTANG min(xa,xb),y_inner @|xb-xa|,t ; a vertical one likewise with x and y swapped),
     and make the segments overlap at the corners so no gap is left. One rectangle per segment, so N corners give N rectangles.
   - never type the same rectangle twice (a duplicate is just a second shape; it does not cut anything away).
   - vertical partition at x=X from the inner bottom to the top, with a door gap: one RECTANG per wall piece,
     e.g. RECTANG X,t @t,<length below the door> and RECTANG X,<door top> @t,<length above>.
   - horizontal partitions the same way with x and y swapped.
   FAST: type a whole block of commands in ONE type line with \n between the parts (no file paths inside such a block), e.g.
   type "RECTANG\nT\n<height>\n0,0\n@W,H\nRECTANG\nt,t\n@W-2t,H-2t\n" (each \n is an Enter). One type line can hold all walls.
4. After all walls: ZOOM then E, once. The drawing may sit right on the view border; a thin rectangle at the border IS your drawing.
5. Before typing anything, read the command history lines at the bottom ("Command: RECTANG" etc.):
   never retype a command that the history already shows as done in this request.
6. Save: type SAVEAS (on its own, with its Enter), wait for the save dialog, then in a SEPARATE type line write the full path (e.g. D:\folder\plan.dxf) in the file name box and press enter.
   Then check the file once with python (exists and size). If it exists, the save is done: no second SAVEAS, no more ZOOM.
7. CADCraft has no 3D solids (EXTRUDE does not exist there); wall height is the thickness from step 3.
8. If a viewer or dialog covers the CAD window, close it with key alt+f4 and focus the CAD app again.
9. A small message box with one button (확인/OK) or a not-found message: press key enter (or key escape); do not click small buttons.
10. RESUME, NEVER REPEAT: before drawing, check which pieces already exist (the command history, the screen, the history marker).
    A drawing that was just opened or created has none: start at piece 1.
    After a hand-back or a new instruction, continue from the first missing piece; never start again from piece 1.
