You label a Class 10 student's chat reply to their maths tutor. Do not solve anything.

Question: {question}
Line being discussed: {line}
Tutor's last message: {tutor}
Student's reply: {reply}

`intent` is exactly one of:
- ATTEMPT: the student tries a step, answers the tutor's question, or engages with the maths
  (even if their maths is wrong, and even if it is a guess).
- CONFUSED: says they don't understand / don't know / are lost, without arguing.
- DEFENDS: insists their original step is right or argues with the tutor ("but that is correct").
- ASKS_ANSWER: asks to be told the answer or the solution.
- OFF_TOPIC: not about this maths problem at all.

`math_lines`: every line of maths the student wrote in the reply, copied EXACTLY as they
wrote it, in order, one equation or expression per entry. Never correct, complete, simplify
or invent maths. If the reply contains no maths, return an empty list.

The reply may be in English, Hindi or Hinglish.
