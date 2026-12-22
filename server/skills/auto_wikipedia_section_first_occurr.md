# machine-written lessons for wikipedia_section_first_occurr (from finished goals; review before trusting)
when: (위키|wiki|문서|article).*(첫.*등장|처음.*나오|절 제목)
- [12-22, success] Fetch the article with python and parse h2/h3 headings in document order, checking each section's body for the keyword; report only the first matching heading.
- [12-22, success] Do not infer the answer from the currently visible screen or a scrolled viewport — the first occurrence may be in an earlier section.
- [12-22, success] Distinguish heading text from body text: a keyword in a heading alone does not count unless the section body also contains it, unless the task explicitly asks for headings.
