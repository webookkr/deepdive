# telling or copying text that is on the screen (titles, names, numbers, messages)
when: (제목|문구|내용|글|이름|메시지|숫자|가격).*(말해|알려|읽어|그대로|복사|옮겨)|read.*(title|text|headline)
1. Small text in a screenshot is easy to misread. Take the words from text, not from the picture: ui lists the names of links and
   headings on a page (ui <a word of it> narrows the list); for a file, read it with python. Copy that text letter by letter.
2. If you did read it from the picture, look one word of it up with ui. 0 elements means it was misread: read again from the ui list.
3. If the words make no sense as a sentence, they were misread. Do not answer with them.
