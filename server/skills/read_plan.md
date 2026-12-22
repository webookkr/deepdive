# reading a drawing (floor plan, site plan, section) before building or measuring from it
when: 도면|평면도|배치도|단면도|입면도|\bplans?\b|drawing|blueprint
Most failures come from reading, not from building. Do these in order; write every result down with note, an image is only visible for one turn.
PLAN STEPS for building from drawing sheets (the supervisor uses exactly these, one instruction per line, filling in the file names only):
   A. axis labels, dimension chains and printed totals from close-ups (steps 1-4).
   B. for EACH sheet, one instruction: "<sheet>: Plan → grid → cells → close-ups of the cells image → 0/1 rows → boxes → overlay → see overlay →
      correct → add_floor". Done when the overlay was looked at and fits, and add_floor printed its pieces. (steps 5-6)
   C. build every line that add_floor printed (pieces.json); no other calculation is needed.   D. export and check (step 8).
   The supervisor never states which cells or ranges are building, not even as a summary of earlier notes: pieces.json is the only source.
   Do not take notes in Notepad: use note, and files written with python.
1. LAYOUT: see <path> once per sheet. Several sheets or floors are several outlines: never assume that one floor equals another.
2. CLOSE-UPS: the whole sheet is shrunk, so its small text is not reliable. Read labels, dimensions and corners only from close-ups:
   see <path> <x0> <y0> <x1> <y1> (0-1000 grid of the image). One strip along each dimension chain, then one per part of the building.
   If a number is still not clear, take a smaller region. Never fill in a number that you could not read; do not round it to its neighbours.
   A small drawing whose numbers are listed as plain text needs no close-ups.
3. DIRECTION: read the axis labels at BOTH ends of both axes and write: "top = <label>, bottom = <label>, left = <label>, right = <label>".
   The model has y growing upward, so the BOTTOM line of the drawing gets the smallest model y. Build the coordinate list in that order.
4. DIMENSIONS: write the chain as pairs <label>-<label> = <number>, one per gap. Then read the overall dimension printed on the drawing from
   its own close-up. In python keep it as its own variable (printed_total_x, printed_total_y) and compare it with the sum of the chain.
   Never type the computed sum in as the expected value, and never change a CHECK to make it pass: when a check fails, the reading is
   wrong, so look at the close-ups again. If no overall dimension is printed, say so instead of printing "ok".
5. OUTLINE by grid cells, never in words like "main block": use the ready python helper (no need to write your own drawing code):
   plan_tools is already set up for the python command: the import below just works, there is no file to find or copy. The first python step
   is this import together with the first sheet. The drawings are in the folder the goal names.
   from plan_tools import Plan
   p = Plan(<image path>, x=[(<label>, <mm>), ...left to right], y=[(<label>, <mm>), ...bottom to top], px={<label>: <pos>, ...})
     mm = summed positions along the chain; px = where at least two far-apart lines per axis are, on the 0-1000 grid of the whole image
     (x lines: across, y lines: down). It prints CHECK same_scale.
   p.grid(r"D:\freefall\work\grid_<sheet>.png")    see it: every red line must lie on the printed line with the same label. If not, fix px or the chain.
   p.cells(r"D:\freefall\work\cells_<sheet>.png")  the sheet with a name in every cell. Look at it in 4 to 6 close-ups that cover all cells and
     write for each row, top row first, a string with 1 = roofed building, 0 = outside (court, terrace, deck, stairs outside, road, blank paper).
     A cell with rooms, room names or inner walls is building; paving or planting patterns are outside.
   When a wall crosses a cell, measure that cell in its own close-up and give the building part as rectangles in mm (cuts);
   a slanted or curved wall becomes a few steps that follow it.
   Do this for EVERY sheet from its own picture. If two sheets come out the same, put the same region of both next to each other and look
   again at the edges before you believe it.
6. OVERLAY, before anything is built:  b = p.boxes(rows, cuts) ; p.overlay(b, r"D:\freefall\work\overlay_<sheet>.png")
   then p.add_floor(<sheet>, b, z0=<height of the floors below>, height=<floor height>) writes the pieces and prints one line per box
   (add new=True for the FIRST sheet of a job, so that pieces of an older job are dropped).
   boxes also prints LOOK AGAIN cells: look at each of them in a close-up.
   See each overlay whole and in close-ups. Red must cover all of the building and nothing outside it. Name every cell that is wrong, correct
   the rows, and draw again until it fits. Anything you noted as unclear must be settled by a close-up first; do not choose the bigger shape.
7. Only then build, line by line, exactly what add_floor printed last.
8. AFTER BUILDING, compare with the list piece by piece, not by count: read the exported file with python and print for every piece whether
   its corner points are there (PIECE <name> ok|MISSING), and the overall size against the printed totals. Build what is missing.
