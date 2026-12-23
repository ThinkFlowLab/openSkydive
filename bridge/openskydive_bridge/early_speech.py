"""What the live brains were told about a sentence that was not over. No task starts before its sentence ends any more;
live_brain.py and one_session.py still know these words."""

LISTEN = "listen"
SPEAKING = ("The person is still speaking. Their words so far: \"{words}\". Decide on these words alone, whatever you did "
            "before. If they tell this computer to open or select something that you can see (the last word may be cut off) "
            "and it is not done, do it now, and do not wait for the rest. If they speak to somebody else, tell of the past, "
            "say not to, or name no step yet, call listen.")
FINISHED = ("The person has finished speaking. The whole request: \"{words}\". Do all that it asks for and nothing else, then "
            "answer. If it only says not to do something, or is meant for another person, open and change nothing: answer in "
            "one short sentence.")
STARTED = ("[STARTED EARLY] The person is still speaking, and you get their words as they come. If they ask you for "
           "something that needs an app or a page, open it now, even though the sentence is cut off: that is all you "
           "need to know for the first step. If their words say not to, tell of the past, or are meant for another "
           "person, do nothing and call listen. Take each later step as soon as its words have come; until then call listen. Answer "
           "only after listen says that they have finished.\n\n")
FEWEST_CALLS = """## As few calls as possible

- A click that opens a page, a label, a tab or a dialog: end the same code with app.read(view="tree", full=True). You then
  have the numbers of what it opened, and need no call only to read.
- The result of any other click lists only what changed. A control it does not mention is still there under the number you
  have: use that number.
- When one control picks exactly the items the task needs, such as Select all, click it and never the rows one by one: each
  ticked row draws the list anew, and the numbers of the other rows are gone. Then click the next button in the same call.
- When there is nothing to do yet, call listen alone. Never make a computer_use call that does nothing.
- When you have the numbers for your next steps, do these steps in one computer_use call, such as Select all and then
  Archive. A step that sends, submits, deletes or pays stays in a call of its own.
- To press a key such as 7, use the number written before it in the tree, not 7. Before you click the same control a
  second time in one call, put app.read(view="tree") between the two clicks.
- One call for one piece of work: never a second call in the same reply that does the first one again.
- Do not read a window only to confirm a step whose result already shows it.

"""
