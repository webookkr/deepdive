# Vampire Crawlers — Skill File

## Core Controls
- Dungeon: w=forward, s=back, q=turn left 90°, e=turn right 90°. Arrow keys, number keys, space do nothing in dungeon.
- Battle: a/d move card highlight left/right, enter plays selected card, space ends turn. Number keys, r, f, tab, t do nothing.
- Reward/shop/level-up screens: cursor is usually locked — use a/d + enter; if cursor unlocks, click works.

## Traps to Avoid
- NEVER press esc in dungeon — it opens the pause menu which traps you in repeated esc/enter loops with 0% screen change.
- Pause menu '메인 메뉴' and '중지' abandon the run — never click them.
- If w produces no screen change, you face a wall: turn with q/e or back up with s.
- When mana is 0 and only 1+ cost cards remain in hand, enter does nothing — press space immediately to end turn.
- Clicking empty areas during battle to dismiss tooltips fails — never use clicks in combat; rely on keys only.
- A long run of enter/space/a/d with 0% screen change means you are NOT in battle — stop immediately and plan dungeon movement (w/q/e/s) instead.
- Me Calendar popup (bottom-right overlay) cannot be dismissed by clicking X — ignore it entirely; it does not block keyboard input.
- Alt+F4 is not supported by this hand ('f4' is an unknown key) — do not attempt to close external windows via keyboard shortcuts; ignore overlapping windows and continue game input.
- An overlapping cmd.exe window cannot be dismissed by clicking its X or minimize button, but the game still receives keyboard input — ignore the window and keep sending w/q/e/a/d/enter/space.
- If a long sequence of keys produces 0% screen change repeatedly, you are likely stuck in an unwanted menu (e.g., pause) — press esc once to exit menus before resuming dungeon/battle movement.
- After battle ends, a reward overlay can block dungeon movement (w/q/e produce 0%) — resolve the reward with a/d+enter or space before attempting any movement keys.
- 'wait' is not a valid key — use the {"wait": 1.5} step type for delays instead of pressing a wait key.

## Battle Lessons
- Always play 0-cost (FREE) cards first each turn — they work regardless of mana and conserve it for higher-cost follow-ups.
- Play cards in ascending cost order (0→1→2) each turn to maintain combo multiplier; same-cost repeats reset combo to x1.
- 빛의 서 / 빈책 (mana restore, 0-cost) played first raises available mana, enabling follow-up 1–2 cost cards — prioritize it early.
- When mana is 0 and all hand cards cost ≥1, only space (end turn) works — do not spam enter; it produces no effect.
- Pressing 'a' when already on the leftmost card does nothing — check highlight position before pressing a/d repeatedly.
- During battle, movement keys (w/s/q/e) have no effect — detect combat screen and handle battle before any pending move steps.
- If enter produces 0% change during battle, press a or d to shift card selection first, then retry enter.
- Spamming enter with no hand change (≤2% screen change) means no card is playable — press space to end the turn instead.
- After OVERKILL banner, reward screen may be delayed; if it does not appear after one space, try enter before retrying space.
- When mana is 0 and selected card costs ≥1, use a/d to shift highlight to a 0-cost card before pressing enter — otherwise enter does nothing.
- If multiple consecutive enters produce ≤2% change, stop immediately and press space — do not keep spamming enter.
- Defense cards (방어력) should be played before attack cards when HP is low to maximize damage absorption.
- 0-cost whip (채찍) deals 39 AoE damage to all enemies — play it first in multi-enemy fights for maximum value.
